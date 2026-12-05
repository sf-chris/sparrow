/** Whether this browser plays HLS itself (Safari, every iPhone browser). */
export const NATIVE_HLS =
  typeof document !== "undefined" &&
  !!document.createElement("video").canPlayType("application/vnd.apple.mpegurl");

/** The video this browser decodes, as the server names it. HEVC and AV1 count
 * only when their 10-bit profiles play too (most such files are 10-bit). A
 * browser that streams through hls.js needs Media Source support as well. */
export const decodes = (
  element: HTMLVideoElement | null = typeof document !== "undefined"
    ? document.createElement("video")
    : null,
) => {
  const plays = (codecs: string[]) =>
    codecs.every((c) => {
      const type = `video/mp4; codecs="${c}"`;
      return (
        !!element?.canPlayType(type) &&
        (NATIVE_HLS || !!window.MediaSource?.isTypeSupported?.(type))
      );
    });
  const found = ["h264"];
  if (element?.canPlayType('video/webm; codecs="vp9"')) found.push("vp9");
  if (plays(["hvc1.1.6.L120.90", "hvc1.2.4.L120.90"])) found.push("hevc");
  if (plays(["av01.0.08M.08", "av01.0.08M.10"])) found.push("av1");
  return found;
};
