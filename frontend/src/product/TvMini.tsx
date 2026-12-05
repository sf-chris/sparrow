import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Pause, Play, Square, Tv, X } from "lucide-react";
import { resumeCast, stopTv, toggleTv, useCast } from "./googleCast";

/** Playing on the TV while browsing: a small player in the corner, as on
 *  YouTube. Back to the film, play or pause, stop it on the TV, or hide the
 *  player (the TV plays on; the next thing sent to it shows it again). */
export default function TvMini({ watching }: { watching: boolean }) {
  const cast = useCast();
  const navigate = useNavigate();
  const [hidden, setHidden] = useState("");
  useEffect(() => resumeCast(), []);
  const media = cast.media;
  if (watching || !media || media.ended || media.failed || hidden === media.session) return null;
  const played = media.duration ? Math.min(100, (100 * media.time) / media.duration) : 0;
  return (
    <aside className="tv-mini" aria-label={`Playing on ${cast.device}`}>
      <button
        type="button"
        className="tv-mini-open"
        title="Back to it"
        onClick={() => navigate(`/watch/${media.asset}`)}
      >
        {media.poster ? (
          <img src={media.poster} alt="" />
        ) : (
          <span className="tv-mini-art">
            <Tv size={20} strokeWidth={2} aria-hidden="true" />
          </span>
        )}
        <span className="tv-mini-text">
          <strong>{media.title || "Playing"}</strong>
          <span>
            {media.detail ? `${media.detail} · ` : ""}On {cast.device}
          </span>
        </span>
      </button>
      <button
        type="button"
        className="icon-button"
        aria-label={media.paused ? "Play on the TV" : "Pause on the TV"}
        onClick={toggleTv}
      >
        {media.paused ? (
          <Play size={20} fill="currentColor" strokeWidth={0} />
        ) : (
          <Pause size={20} fill="currentColor" strokeWidth={0} />
        )}
      </button>
      <button
        type="button"
        className="icon-button"
        aria-label="Stop playing on the TV"
        title="Stop playing on the TV"
        onClick={stopTv}
      >
        <Square size={16} fill="currentColor" strokeWidth={0} />
      </button>
      <button
        type="button"
        className="icon-button"
        aria-label="Hide this player"
        title="Hide this player (it keeps playing on your TV)"
        onClick={() => setHidden(media.session)}
      >
        <X size={20} strokeWidth={2.25} />
      </button>
      <span className="tv-mini-progress" aria-hidden="true">
        <span style={{ width: `${played}%` }} />
      </span>
    </aside>
  );
}
