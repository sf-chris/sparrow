import InstallApp from "./InstallApp";
import { TvSettings } from "./TvRemote";
import ThemePicker from "./ThemePicker";
import { useState, type ReactNode } from "react";
import { ArrowRight } from "lucide-react";
import {
  api,
  patch,
  type Preferences as Values,
  type Effective,
  type User,
  type Policy,
} from "./api";
import {
  ErrorNote,
  Field,
  LimitInput,
  Loading,
  Page,
  SaveBar,
  languageName,
  parseLanguages,
  useResource,
} from "./ui";
import {
  StorageOptions,
  places,
  useDestinations,
  type Destinations,
} from "./StoragePicker";

export const quality = [
  ["480p", "Standard · 480p"],
  ["720p", "HD · 720p"],
  ["1080p", "Full HD · 1080p"],
  ["2160p", "4K · 2160p"],
];
/** "1080p" → "Full HD · 1080p"; anything else as it is. */
export const qualityName = (value?: string) =>
  quality.find(([key]) => key === value)?.[1] || value || "";
export function PreferenceFields({
  values,
  onChange,
  sources,
  onReset,
  destinations,
  request = false,
  policy,
}: {
  values: Values;
  onChange: (key: keyof Values, value: unknown) => void;
  sources?: Record<string, string>;
  onReset?: (key: keyof Values) => void;
  /** Shows where new titles go, when there is more than one place. */
  destinations?: Destinations | null;
  /** One request: picture and size first, no series or storage defaults. */
  request?: boolean;
  /** The household's limits: no choice above them is offered. */
  policy?: Policy;
}) {
  const rank = (value: string) => quality.findIndex(([key]) => key === value);
  const allowed = policy
    ? quality.filter(([key]) => rank(key) <= rank(policy.max_quality))
    : quality;
  function field(
    key: keyof Values,
    label: string,
    control: ReactNode,
    hint?: string,
  ) {
    return (
      <div className="preference" key={key}>
        <Field label={label} hint={hint}>
          {control}
        </Field>
        {sources?.[key] === "personal" ? (
          <div className="source">
            <span>Yours</span>
            <button type="button" onClick={() => onReset?.(key)}>
              Use household setting
            </button>
          </div>
        ) : sources?.[key] === "policy" ? (
          <div className="source">
            <span>Server limit</span>
          </div>
        ) : null}
      </div>
    );
  }
  function select(key: keyof Values, options: string[][]) {
    return (
      <select
        value={String(values[key])}
        onChange={(e) => onChange(key, e.target.value)}
      >
        {options.map(([value, label]) => (
          <option value={value} key={value}>
            {label}
          </option>
        ))}
      </select>
    );
  }
  const sound = (
    <fieldset className="preference-group">
      <legend>Sound and subtitles</legend>
      <div className="form-grid">
        {field(
          "subtitle_auto_prepare",
          "Include subtitles",
          <span className="check">
            <input
              type="checkbox"
              checked={values.subtitle_auto_prepare ?? true}
              onChange={(e) =>
                onChange("subtitle_auto_prepare", e.target.checked)
              }
            />
            Find subtitles automatically
          </span>,
        )}
        {field(
          "verify_subtitles",
          "Subtitle agent",
          <span className="check">
            <input
              type="checkbox"
              checked={values.verify_subtitles ?? false}
              onChange={(e) => onChange("verify_subtitles", e.target.checked)}
            />
            Check, fix or write every subtitle with AI
          </span>,
          "Needs a Z.ai key. Off: timing is still fixed automatically.",
        )}
        {field(
          "audio_pref",
          "Preferred audio",
          select("audio_pref", [
            ["original", "Original language"],
            ["any", "Any audio"],
            ["en", "English"],
            ["es", "Spanish"],
            ["fr", "French"],
            ["de", "German"],
            ["ja", "Japanese"],
            ["ko", "Korean"],
            ["zh", "Chinese"],
            ["it", "Italian"],
            ["pt", "Portuguese"],
          ]),
        )}
        {field(
          "subtitle_languages",
          "Subtitle languages",
          <input
            key={values.subtitle_languages.join(",")}
            defaultValue={values.subtitle_languages
              .map(languageName)
              .join(", ")}
            autoCapitalize="words"
            spellCheck={false}
            onBlur={(e) =>
              onChange("subtitle_languages", parseLanguages(e.target.value))
            }
          />,
          "In order, like English, Spanish.",
        )}
        {field(
          "subtitle_mode",
          "Show subtitles",
          select("subtitle_mode", [
            ["auto", "In my languages"],
            ["always", "Always"],
            ["off", "Off"],
          ]),
        )}
        {field(
          "subtitle_kind",
          "Subtitle style",
          select("subtitle_kind", [
            ["full", "Full dialogue"],
            ["forced", "Foreign dialogue only"],
            ["sdh", "Dialogue and sounds"],
          ]),
        )}
        {field(
          "require_subtitles",
          "New arrivals",
          <span className="check">
            <input
              type="checkbox"
              checked={values.require_subtitles}
              onChange={(e) =>
                onChange("require_subtitles", e.target.checked)
              }
            />
            Wait for subtitles
          </span>,
        )}
      </div>
    </fieldset>
  );
  const picture = (
    <fieldset className="preference-group">
      <legend>Picture and file size</legend>
      <div className="form-grid">
        {field(
          "preferred_quality",
          "Preferred quality",
          select("preferred_quality", allowed),
        )}
        {field(
          "min_quality",
          "Lowest quality",
          select("min_quality", [["any", "Any"], ...allowed]),
        )}
        {field(
          "max_file_size_gb",
          "File size limit (GB)",
          <LimitInput
            max={policy?.max_file_size_gb || 1000}
            step={0.5}
            value={values.max_file_size_gb}
            onChange={(value) => onChange("max_file_size_gb", value)}
          />,
          "Per file.",
        )}
        {field(
          "prefer_smaller_files",
          "Smaller files",
          <span className="check">
            <input
              type="checkbox"
              checked={values.prefer_smaller_files}
              onChange={(e) =>
                onChange("prefer_smaller_files", e.target.checked)
              }
            />
            Prefer them at the same quality
          </span>,
        )}
      </div>
    </fieldset>
  );
  const series = (
    <fieldset className="preference-group">
      <legend>Series</legend>
      <div className="form-grid">
        {field(
          "monitoring",
          "New episodes",
          select("monitoring", [
            ["exact", "Only what I request"],
            ["keep_current", "Add them as they air"],
          ]),
          "You can change this on each request.",
        )}
      </div>
    </fieldset>
  );
  const storage =
    places(destinations).count > 1 ? (
      <fieldset className="preference-group">
        <legend>Storage</legend>
        <div className="form-grid">
          {field(
            "storage",
            "New titles go to",
            <select
              value={values.storage || "auto"}
              onChange={(e) => onChange("storage", e.target.value)}
            >
              <StorageOptions destinations={destinations} ask />
            </select>,
            "Automatic keeps a show together, then picks by free space.",
          )}
        </div>
      </fieldset>
    ) : null;
  // One request leads with what it's for: the picture and file size it wants.
  // The sheet has its own episodes and storage choices.
  return (
    <div className="preference-groups">
      {request ? (
        <>
          {picture}
          {sound}
        </>
      ) : (
        <>
          {sound}
          {picture}
          {series}
          {storage}
        </>
      )}
    </div>
  );
}

export default function Preferences({
  user,
  welcome = false,
  onChanged,
  continueSetup = false,
}: {
  user: User;
  welcome?: boolean;
  onChanged: () => void;
  continueSetup?: boolean;
}) {
  const ownerSetup = welcome && user.role === "admin";
  const destinations = useDestinations();
  const resource = useResource(async () => {
    if (ownerSetup) {
      const data = await api<{ defaults: Values; policy: Policy }>(
        "/admin/defaults",
      );
      return {
        effective: {
          values: data.defaults,
          sources: {},
          policy: data.policy,
        } as Effective,
        overrides: {},
      };
    }
    return api<{ effective: Effective; overrides: Partial<Values> }>(
      "/preferences",
    );
  }, [ownerSetup]);
  const [draft, setDraft] = useState<Partial<Values>>({});
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const values = resource.data
    ? { ...resource.data.effective.values, ...draft }
    : null;
  async function save() {
    setBusy(true);
    setError("");
    setSaved(false);
    try {
      if (ownerSetup)
        await api("/admin/defaults", {
          method: "PUT",
          body: JSON.stringify({
            defaults: values,
            policy: resource.data!.effective.policy,
          }),
        });
      await patch("/preferences", { values: ownerSetup ? {} : draft });
      setDraft({});
      setSaved(true);
      await resource.refresh();
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function reset(key: keyof Values) {
    try {
      await patch("/preferences", { values: { [key]: null } });
      setDraft((previous) => {
        const next = { ...previous };
        delete next[key];
        return next;
      });
      await resource.refresh();
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }
  return (
    <Page
      className={welcome ? "welcome" : ""}
      title={
        welcome
          ? ownerSetup
            ? "Household defaults"
            : `Welcome, ${user.name.split(" ")[0]}`
          : "Preferences"
      }
      lede={
        ownerSetup
          ? "Everyone starts with these and can change their own."
          : welcome
            ? "You start with the household’s settings."
            : "Anything you haven’t changed follows the household."
      }
    >
      <ErrorNote error={resource.error} retry={resource.refresh} />
      {!ownerSetup && <ThemePicker user={user} onChanged={onChanged} />}
      {resource.loading && !values ? (
        <Loading label="Loading preferences" />
      ) : (
        values && (
          <>
            <PreferenceFields
              destinations={destinations.data}
              values={values}
              onChange={(key, value) => {
                setDraft({ ...draft, [key]: value });
                setSaved(false);
              }}
              sources={
                ownerSetup
                  ? undefined
                  : {
                      ...resource.data!.effective.sources,
                      ...Object.fromEntries(
                        Object.keys(draft).map((k) => [k, "personal"]),
                      ),
                    }
              }
              onReset={reset}
            />
            <SaveBar
              dirty={!welcome && Object.keys(draft).length > 0}
              sticky={welcome}
              busy={busy}
              saved={saved}
              error={error}
              onSave={save}
              label={
                welcome ? (
                  <>
                    {continueSetup ? "Continue setup" : "Continue"}
                    <ArrowRight size={18} strokeWidth={2.5} />
                  </>
                ) : (
                  "Save"
                )
              }
            />
          </>
        )
      )}
      {!welcome && <TvSettings />}
      {!welcome && <InstallApp />}
    </Page>
  );
}
