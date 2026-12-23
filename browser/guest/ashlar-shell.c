// A shell that is ready before the terminal asks for it.
//
// zsh with this desktop's configuration takes seconds of an emulated
// processor. "ashlar-shell --serve" keeps one started and waiting at its
// prompt; foot runs plain "ashlar-shell", which takes over that shell's
// terminal and passes the bytes between the two. Without a server, or without
// a spare, it becomes an ordinary zsh.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pty.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

static const char *const SHELL = "/bin/zsh";
struct spare { pid_t pid; int ready; };

static struct sockaddr_un address(void) {
	struct sockaddr_un a = { .sun_family = AF_UNIX };
	const char *dir = getenv("XDG_RUNTIME_DIR");
	snprintf(a.sun_path, sizeof a.sun_path, "%s/ashlar-shell", dir ? dir : "/tmp");
	return a;
}

static int start(struct spare *s) {
	int master;
	struct winsize size = { .ws_row = 24, .ws_col = 80 };
	s->ready = 0;
	s->pid = forkpty(&master, NULL, NULL, &size);
	if (s->pid == 0) {
		signal(SIGCHLD, SIG_DFL);
		setenv("TERM", "foot", 1);
		setenv("COLORTERM", "truecolor", 1);
		setenv("ASHLAR_SPARE", "1", 1);
		execl(SHELL, SHELL, (char *)NULL);
		_exit(127);
	}
	if (s->pid < 0) return -1;
	fcntl(master, F_SETFD, FD_CLOEXEC);
	return master;
}

static void hand_over(int client, int master, struct spare *s) {
	struct iovec body = { s, sizeof *s };
	union { char room[CMSG_SPACE(sizeof(int))]; struct cmsghdr align; } control = { 0 };
	struct msghdr m = { .msg_iov = &body, .msg_iovlen = 1,
		.msg_control = control.room, .msg_controllen = sizeof control.room };
	struct cmsghdr *c = CMSG_FIRSTHDR(&m);
	c->cmsg_level = SOL_SOCKET; c->cmsg_type = SCM_RIGHTS; c->cmsg_len = CMSG_LEN(sizeof(int));
	memcpy(CMSG_DATA(c), &master, sizeof(int));
	sendmsg(client, &m, MSG_NOSIGNAL);
}

static int serve(void) {
	struct sockaddr_un a = address();
	unlink(a.sun_path);
	int door = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
	if (door < 0 || bind(door, (void *)&a, sizeof a) < 0 || listen(door, 8) < 0) { perror("ashlar-shell"); return 1; }
	signal(SIGCHLD, SIG_IGN);
	struct spare s;
	int master = start(&s);
	for (;;) {
		// while there is no spare, the next one waits a little: the terminal
		// that just opened needs the processor more
		struct pollfd p[2] = { { door, POLLIN, 0 }, { s.ready ? -1 : master, POLLIN, 0 } };
		int n = poll(p, 2, master < 0 ? 2500 : -1);
		if (n == 0) { master = start(&s); continue; }
		if (p[1].revents & POLLIN) s.ready = 1; // its prompt is there
		else if (p[1].revents) { close(master); master = -1; }
		if (!(p[0].revents & POLLIN)) continue;
		int client = accept4(door, NULL, NULL, SOCK_CLOEXEC);
		if (client < 0) continue;
		if (master >= 0) { hand_over(client, master, &s); close(master); master = -1; }
		close(client);
	}
}

static int take(struct spare *s) {
	struct sockaddr_un a = address();
	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0), master = -1;
	if (fd < 0 || connect(fd, (void *)&a, sizeof a) < 0) { if (fd >= 0) close(fd); return -1; }
	struct iovec body = { s, sizeof *s };
	union { char room[CMSG_SPACE(sizeof(int))]; struct cmsghdr align; } control;
	struct msghdr m = { .msg_iov = &body, .msg_iovlen = 1,
		.msg_control = control.room, .msg_controllen = sizeof control.room };
	if (recvmsg(fd, &m, MSG_CMSG_CLOEXEC) == sizeof *s) {
		struct cmsghdr *c = CMSG_FIRSTHDR(&m);
		if (c && c->cmsg_type == SCM_RIGHTS) memcpy(&master, CMSG_DATA(c), sizeof(int));
	}
	close(fd);
	return master;
}

static volatile sig_atomic_t resized;
static void on_resize(int sig) { (void)sig; resized = 1; }

static void copy_size(int master) {
	struct winsize size;
	if (ioctl(0, TIOCGWINSZ, &size) == 0) ioctl(master, TIOCSWINSZ, &size);
}

static int put(int fd, const char *bytes, ssize_t n) {
	while (n > 0) {
		ssize_t w = write(fd, bytes, n);
		if (w < 0 && errno == EINTR) continue;
		if (w <= 0) return -1;
		bytes += w; n -= w;
	}
	return 0;
}

int main(int argc, char **argv) {
	if (argc > 1 && !strcmp(argv[1], "--serve")) return serve();
	struct spare s;
	int master = isatty(0) ? take(&s) : -1;
	if (master < 0) { execl(SHELL, SHELL, (char *)NULL); return 127; }

	struct sigaction act = { .sa_handler = on_resize };
	sigaction(SIGWINCH, &act, NULL);
	struct termios raw;
	tcgetattr(0, &raw);
	cfmakeraw(&raw);
	tcsetattr(0, TCSANOW, &raw);
	copy_size(master);
	if (s.ready) {
		// drop the prompt drawn for a terminal of another size and an earlier
		// time; the shell draws a new one (disk.sh adds the trap)
		tcflush(master, TCIFLUSH);
		kill(s.pid, SIGUSR1);
	}

	char bytes[16384];
	for (;;) {
		struct pollfd p[2] = { { 0, POLLIN, 0 }, { master, POLLIN, 0 } };
		if (resized) { resized = 0; copy_size(master); }
		if (poll(p, 2, -1) < 0) { if (errno == EINTR) continue; return 1; }
		if (p[1].revents) {
			ssize_t n = read(master, bytes, sizeof bytes);
			if (n <= 0) return 0; // the shell has ended
			if (put(1, bytes, n) < 0) return 0;
		}
		if (p[0].revents) {
			ssize_t n = read(0, bytes, sizeof bytes);
			if (n <= 0) return 0; // the window was closed
			if (put(master, bytes, n) < 0) return 0;
		}
	}
}
