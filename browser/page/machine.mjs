// What the saved machine and the page that resumes it must agree on: a
// snapshot only fits the same memory, processors and devices.
export const MACHINE = {
  // Only what is used takes memory. The wallpaper's loader allows itself a
  // share of the total, and 768 is too little for it.
  memoryMiB: 1536,
  cpus: 2,
  worker: true,
  display: { width: 1280, height: 720 },
};
