import { onBeforeUnmount, watch, type WatchSource } from "vue";

export function useDebouncedWatch<T>(
  source: WatchSource<T> | WatchSource<T>[],
  callback: () => void,
  delayMs = 220
): void {
  let timer: ReturnType<typeof setTimeout> | null = null;

  watch(source, () => {
    if (timer !== null) {
      clearTimeout(timer);
    }
    timer = setTimeout(() => {
      timer = null;
      callback();
    }, delayMs);
  });

  onBeforeUnmount(() => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  });
}
