import { useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Check, Copy } from "lucide-react";
import { post } from "./api";
import { loadScreens } from "./googleCast";
import { secureElsewhere } from "./secure";
import { ErrorNote, Field, Page } from "./ui";

/** Putting the app on an Android TV, Google TV or Fire TV: two steps on the
 *  TV, one command on a laptop on its Wi-Fi (tv_app.py's install script). */
function InstallSteps() {
  const [copied, setCopied] = useState(false);
  // The secure address works from any house; else this one (at home).
  const server = secureElsewhere() ?? window.location.origin;
  const command = `curl -fsSL ${server}/api/v1/tv/install.sh | sh -s TV-ADDRESS`;
  return (
    <details className="disclosure tv-install">
      <summary>The app isn’t on the TV yet</summary>
      <ol>
        <li>
          On the TV: Settings › Device Preferences › About, press OK on Build seven
          times. Then Developer options › USB debugging, on.
        </li>
        <li>
          On a laptop on the TV’s Wi-Fi, run this with the TV’s address (Settings ›
          Network &amp; Internet):
          <div className="dl-command">
            <code>{command}</code>
            <button
              type="button"
              className="btn quiet"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(command);
                  setCopied(true);
                } catch {
                  setCopied(false);
                }
              }}
            >
              {copied ? <Check size={16} strokeWidth={2.5} /> : <Copy size={16} strokeWidth={2.25} />}
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
        </li>
        <li>Sparrow opens on the TV with a code. Enter it here.</li>
      </ol>
    </details>
  );
}

/** Connect a TV with Sparrow's TV app: the code it shows (scanning its QR
 *  code fills it in) and a name for it. Then Play on TV lists it. */
export default function TvConnect() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [code, setCode] = useState(params.get("code") ?? "");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const back = params.get("back");
  async function connect(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const connected = await post<{ name: string }>("/screens/pair", {
        code,
        name: name.trim() || "TV",
      });
      setDone(connected.name);
      void loadScreens();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const leave = () => navigate(back?.startsWith("/") ? back : "/", { replace: true });
  return (
    <Page title="Connect a TV">
      {done ? (
        <section className="section tv-connected" role="status">
          <p>
            <strong>{done}</strong> is connected. Choose something and press Play on TV.
          </p>
          <div className="savebar">
            <button className="btn primary" autoFocus onClick={leave}>
              Done
            </button>
          </div>
        </section>
      ) : (
        <form className="form" onSubmit={connect}>
          <Field label="Code on the TV">
            <input
              className="num tv-code"
              value={code}
              onChange={(e) => setCode(e.target.value.toUpperCase())}
              autoComplete="off"
              autoCapitalize="characters"
              spellCheck={false}
              maxLength={12}
              autoFocus={!code}
              required
            />
          </Field>
          <Field label="Name" hint="As Play on TV will list it.">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Living room"
              maxLength={40}
              autoFocus={!!code}
            />
          </Field>
          <ErrorNote error={error} />
          <InstallSteps />
          <div className="savebar">
            {back && (
              <button type="button" className="btn quiet" onClick={leave}>
                Cancel
              </button>
            )}
            <button className="btn primary" disabled={busy || !code.trim()}>
              {busy ? "Connecting…" : "Connect"}
            </button>
          </div>
        </form>
      )}
    </Page>
  );
}
