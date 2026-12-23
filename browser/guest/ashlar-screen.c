// Shows a headless sway on the page's screen.
//
// sway cannot drive the browser's virtual GPU here: a machine whose GPU
// holds pictures cannot be saved, and resuming a saved desktop is what makes
// this start in seconds. So sway draws to a headless output, and this copies
// the parts that changed to /dev/fb0, which the page reads.
//
// The pointer is left out on purpose. The page shows the visitor's own, which
// moves without waiting for the guest.
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/fb.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include "wlr-screencopy-client.h"

static struct wl_shm *shm;
static struct wl_output *output;
static struct zwlr_screencopy_manager_v1 *manager;

static struct wl_buffer *buffer;
static uint8_t *pixels, *screen;
static uint32_t width, height, stride;
static struct fb_var_screeninfo var;
static struct fb_fix_screeninfo fix;
static int first = 1;

static void die(const char *what) { perror(what); exit(1); }

static void next_frame(void);

static void on_buffer(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t format,
		uint32_t w, uint32_t h, uint32_t s) {
	if (format != WL_SHM_FORMAT_XRGB8888 && format != WL_SHM_FORMAT_ARGB8888) return;
	if (buffer && w == width && h == height && s == stride) return;
	if (buffer) { wl_buffer_destroy(buffer); munmap(pixels, (size_t)stride * height); }
	width = w; height = h; stride = s; first = 1;
	size_t size = (size_t)s * h;
	int fd = memfd_create("ashlar-screen", MFD_CLOEXEC);
	if (fd < 0 || ftruncate(fd, size) < 0) die("memfd");
	pixels = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (pixels == MAP_FAILED) die("mmap");
	struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, size);
	buffer = wl_shm_pool_create_buffer(pool, 0, w, h, s, format);
	wl_shm_pool_destroy(pool);
	close(fd);
}
static void on_buffer_done(void *d, struct zwlr_screencopy_frame_v1 *f) {
	if (!buffer) { fprintf(stderr, "no usable pixel format\n"); exit(1); }
	// the first copy must not wait for something to change
	if (first) zwlr_screencopy_frame_v1_copy(f, buffer);
	else zwlr_screencopy_frame_v1_copy_with_damage(f, buffer);
}
static void show(uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
	if (x >= var.xres || y >= var.yres) return;
	if (w > var.xres - x) w = var.xres - x;
	if (h > var.yres - y) h = var.yres - y;
	for (uint32_t row = y; row < y + h; row++)
		memcpy(screen + (size_t)row * fix.line_length + x * 4,
			pixels + (size_t)row * stride + x * 4, w * 4);
}
// Damage arrives before "ready", and the pixels are only complete at ready.
static struct { uint32_t x, y, w, h; } rects[64];
static unsigned rect_count;
static void on_damage(void *d, struct zwlr_screencopy_frame_v1 *f,
		uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
	if (rect_count < 64) { rects[rect_count].x = x; rects[rect_count].y = y;
		rects[rect_count].w = w; rects[rect_count].h = h; }
	rect_count++;
}
static void on_ready(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t a, uint32_t b, uint32_t c) {
	if (first || rect_count > 64) show(0, 0, width, height);
	else for (unsigned i = 0; i < rect_count; i++) show(rects[i].x, rects[i].y, rects[i].w, rects[i].h);
	first = 0;
	zwlr_screencopy_frame_v1_destroy(f);
	next_frame();
}
static void on_failed(void *d, struct zwlr_screencopy_frame_v1 *f) {
	zwlr_screencopy_frame_v1_destroy(f);
	usleep(100000);
	first = 1;
	next_frame();
}
static void on_flags(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t flags) {}
static void on_dmabuf(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t a, uint32_t b, uint32_t c) {}
static const struct zwlr_screencopy_frame_v1_listener frame_listener = {
	.buffer = on_buffer, .flags = on_flags, .ready = on_ready, .failed = on_failed,
	.damage = on_damage, .linux_dmabuf = on_dmabuf, .buffer_done = on_buffer_done,
};
static void next_frame(void) {
	rect_count = 0;
	struct zwlr_screencopy_frame_v1 *f = zwlr_screencopy_manager_v1_capture_output(manager, 0, output);
	zwlr_screencopy_frame_v1_add_listener(f, &frame_listener, NULL);
}

static void on_global(void *d, struct wl_registry *r, uint32_t name, const char *iface, uint32_t version) {
	if (!strcmp(iface, wl_shm_interface.name)) shm = wl_registry_bind(r, name, &wl_shm_interface, 1);
	else if (!strcmp(iface, wl_output_interface.name) && !output)
		output = wl_registry_bind(r, name, &wl_output_interface, 1);
	else if (!strcmp(iface, zwlr_screencopy_manager_v1_interface.name) && version >= 3)
		manager = wl_registry_bind(r, name, &zwlr_screencopy_manager_v1_interface, 3);
}
static void on_global_remove(void *d, struct wl_registry *r, uint32_t name) {}
static const struct wl_registry_listener registry_listener = { on_global, on_global_remove };

int main(void) {
	int fb = open("/dev/fb0", O_RDWR | O_CLOEXEC);
	if (fb < 0) die("/dev/fb0");
	if (ioctl(fb, FBIOGET_VSCREENINFO, &var) < 0 || ioctl(fb, FBIOGET_FSCREENINFO, &fix) < 0) die("fb info");
	if (var.bits_per_pixel != 32) { fprintf(stderr, "fb0 is not 32 bits per pixel\n"); return 1; }
	screen = mmap(NULL, (size_t)fix.line_length * var.yres, PROT_READ | PROT_WRITE, MAP_SHARED, fb, 0);
	if (screen == MAP_FAILED) die("mmap fb0");

	struct wl_display *display = wl_display_connect(NULL);
	if (!display) die("wayland");
	wl_registry_add_listener(wl_display_get_registry(display), &registry_listener, NULL);
	wl_display_roundtrip(display);
	if (!shm || !output || !manager) { fprintf(stderr, "sway lacks shm, an output or screencopy v3\n"); return 1; }
	next_frame();
	while (wl_display_dispatch(display) != -1) {}
	return 1;
}
