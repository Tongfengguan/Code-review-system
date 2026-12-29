import { onWatcherCleanup, watch, type WatchSource } from "vue";

export function useDebouncedWatch<T>(
  source: WatchSource<T> | WatchSource<T>[],
  callback: () => void,
  delayMs = 220
): void {
  watch(source, () => {
    const timer = setTimeout(() => {
      callback();
    }, delayMs);

    onWatcherCleanup(() => {
      clearTimeout(timer);
    });
  });
}
