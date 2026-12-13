import { Heart, HeartCrack } from "lucide-react";
import { Dropdown } from "./Dropdown";
import { statusChoices, type Rating, type Status } from "./marks";

/** Where someone is with a title and whether they loved it: the status menu
 *  (a coloured ball) and a heart, the same on every page (the Library, Your
 *  list, For you picks). `onDislike` adds a broken heart for Didn't like. */
export default function MarkControls({
  title,
  status,
  rating,
  onList,
  onStatus,
  onLove,
  onDislike,
  placeholder = "Add to your list",
  className = "",
  menuClassName = "",
}: {
  title: string;
  status?: Status | "";
  rating?: Rating;
  /** On their list (a status or a rating): the menu offers taking it off. */
  onList: boolean;
  onStatus: (value: Status | "remove" | "") => void;
  onLove: () => void;
  onDislike?: () => void;
  placeholder?: string;
  className?: string;
  menuClassName?: string;
}) {
  return (
    <span className={`lib-mine ${className}`}>
      <Dropdown
        variant="pill"
        value={(status || "") as Status | "remove" | ""}
        // Not on their list: the menu says "Add to your list"; a narrow card
        // can show a shorter word on the pill itself.
        options={statusChoices(onList).map((option) =>
          "value" in option && option.value === "" ? { ...option, short: placeholder } : option,
        )}
        placeholder={placeholder}
        ariaLabel={`${title}, on your list as`}
        title={title}
        className={`${menuClassName} ${status ? "" : "dd-empty"}`}
        onChange={onStatus}
      />
      <LoveButton title={title} on={rating === "loved"} onClick={onLove} />
      {onDislike && <DislikeButton title={title} on={rating === "disliked"} onClick={onDislike} />}
    </span>
  );
}

/** Loved: a heart, filled once it's on. */
export function LoveButton({
  title,
  on,
  onClick,
  size = 16,
  className = "heart",
}: {
  title: string;
  on: boolean;
  onClick: () => void;
  size?: number;
  className?: string;
}) {
  return (
    <button
      type="button"
      className={`${className} ${on ? "on" : ""}`}
      aria-pressed={on}
      aria-label={`Loved: ${title}`}
      title={on ? "Loved" : "Love it"}
      onClick={onClick}
    >
      <Heart size={size} strokeWidth={2.25} fill={on ? "currentColor" : "none"} />
    </button>
  );
}

/** Didn't like: a broken heart, beside Loved. */
export function DislikeButton({
  title,
  on,
  onClick,
  size = 16,
  className = "heart broken",
}: {
  title: string;
  on: boolean;
  onClick: () => void;
  size?: number;
  className?: string;
}) {
  return (
    <button
      type="button"
      className={`${className} ${on ? "on" : ""}`}
      aria-pressed={on}
      aria-label={`Didn’t like: ${title}`}
      title={on ? "You didn’t like this" : "Didn’t like it"}
      onClick={onClick}
    >
      <HeartCrack size={size} strokeWidth={2.25} fill={on ? "currentColor" : "none"} />
    </button>
  );
}
