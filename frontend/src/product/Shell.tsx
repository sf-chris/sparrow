import { useEffect, useRef, useState } from "react";
import {
  NavLink,
  Link,
  Outlet,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { Tv, Search, CircleUser, LogOut } from "lucide-react";
import { post, type User } from "./api";
import { ErrorNote, useSpatialNavigation } from "./ui";
import { Logotype } from "./Brand";
import AddPhone from "./PhoneSignIn";
import { openSecurely, secureElsewhere } from "./secure";
import TvMini from "./TvMini";
import { useAsks } from "./asks";

const SECURE_NOTE = "sparrow.secure-note";

const navigation = [
  { to: "/", label: "Guide", icon: Tv },
  { to: "/discover", label: "Find", icon: Search },
];
/** `requests`: only for people who can request; `admin`: administrators only. */
const settingsGroups: {
  label: string;
  admin: boolean;
  items: { to: string; label: string; requests?: boolean; admin?: boolean }[];
}[] = [
  {
    label: "You",
    admin: false,
    items: [
      { to: "/your-list", label: "Your list" },
      { to: "/settings/requests", label: "Requests", requests: true },
      { to: "/settings", label: "Preferences" },
      // It downloads by itself: an administrator's to set.
      { to: "/settings/following", label: "Following", admin: true },
      { to: "/settings/security", label: "Account" },
      { to: "/settings/logs", label: "Logs" },
    ],
  },
  {
    label: "Household",
    admin: true,
    items: [
      { to: "/settings/people", label: "People" },
      { to: "/settings/defaults", label: "Defaults" },
    ],
  },
  {
    label: "Server",
    admin: true,
    items: [
      { to: "/settings/computers", label: "Computers" },
      { to: "/settings/server", label: "Connections" },
      { to: "/settings/connect", label: "Sparrow Connect" },
      { to: "/setup", label: "Setup" },
    ],
  },
];
const titles: Record<string, string> = {
  "/": "Guide",
  "/discover": "Find",
  ...Object.fromEntries(
    settingsGroups.flatMap((group) => group.items.map((i) => [i.to, i.label])),
  ),
};

export default function Shell({
  user,
  onLogout,
  setupPending = false,
}: {
  user: User;
  onLogout: () => void;
  setupPending?: boolean;
}) {
  const [signingOut, setSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState("");
  async function logout() {
    setSigningOut(true);
    setLogoutError("");
    try {
      await post("/auth/logout");
      onLogout();
    } catch (error) {
      setLogoutError((error as Error).message);
      setSigningOut(false);
    }
  }
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  const index = useRef<HTMLElement>(null);
  const settings = pathname.startsWith("/settings") && user.welcomed;
  const watching = pathname.startsWith("/watch/");
  const guide = pathname === "/" && user.welcomed;
  useSpatialNavigation();
  useEffect(() => {
    window.scrollTo({ top: 0, behavior: "instant" });
    document.title = titles[pathname]
      ? `${titles[pathname]} · Sparrow`
      : "Sparrow";
    index.current
      ?.querySelector<HTMLElement>('[aria-current="page"]')
      ?.scrollIntoView({ block: "nearest", inline: "center" });
  }, [pathname]);
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        navigate("/discover");
        return;
      }
      const typing = (event.target as HTMLElement).closest(
        "input, textarea, select, [contenteditable]",
      );
      if (event.key === "/" && !typing) {
        const search = document.querySelector<HTMLElement>("[data-search]");
        if (search) {
          event.preventDefault();
          search.focus();
        }
      }
    };
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [navigate]);
  const notice = setupPending && user.welcomed && pathname !== "/setup" && (
    <div className="notice" role="status">
      <span>Setup isn’t finished.</span>
      <Link to="/setup">Finish setup</Link>
    </div>
  );
  // At the server's own address once Connect has a secure one: offer it.
  const [secureNote, setSecureNote] = useState(
    () => !!secureElsewhere() && localStorage.getItem(SECURE_NOTE) !== "hidden",
  );
  const secureNotice = secureNote && user.welcomed && (
    <div className="notice secure-notice" role="status">
      <span>
        Sparrow has a secure address that works anywhere, and Chrome plays on
        your TV from it.
      </span>
      <button className="link" onClick={() => void openSecurely(pathname + search)}>
        Switch to it
      </button>
      <button
        className="link"
        onClick={() => {
          localStorage.setItem(SECURE_NOTE, "hidden");
          setSecureNote(false);
        }}
      >
        Not now
      </button>
    </div>
  );
  // Requests waiting for an administrator's OK, on every page but Requests.
  const asks = useAsks(user.role === "admin" && user.welcomed);
  const waiting = asks?.asks.filter((a) => a.state === "waiting") || [];
  const asksNotice = waiting.length > 0 && pathname !== "/settings/requests" && (
    <div className="notice asks-notice" role="status">
      <span>
        {waiting.length === 1
          ? `${waiting[0].by} requested ${waiting[0].title}.`
          : `${waiting.length} requests are waiting for your OK.`}
      </span>
      <Link to="/settings/requests">Review</Link>
    </div>
  );
  const signOut = (
    <div className="sign-out">
      <button className="btn quiet" onClick={logout} disabled={signingOut}>
        <LogOut size={17} strokeWidth={2.25} />
        {signingOut ? "Signing out…" : "Sign out"}
      </button>
      <ErrorNote error={logoutError} />
    </div>
  );
  return (
    <div
      className={`app ${watching ? "on-air" : ""} ${guide ? "on-guide" : ""}`}
    >
      <a className="skip" href="#main-content">
        Skip to content
      </a>
      <header className="masthead">
        <div className="masthead-inner">
          <Link to="/" className="brand" aria-label="Sparrow guide">
            <Logotype />
          </Link>
          {user.welcomed && (
            <nav className="primary-nav" aria-label="Main navigation">
              {navigation.map(({ to, label }) => (
                <NavLink key={to} to={to} end={to === "/"}>
                  {label}
                </NavLink>
              ))}
            </nav>
          )}
          {user.welcomed && (
            <AddPhone
              round
              admin={user.role === "admin"}
              path={settings ? "/" : pathname + search}
            />
          )}
          {!user.welcomed && <div className="welcome-exit">{signOut}</div>}
          {user.welcomed && (
            <NavLink
              to="/settings"
              className="account"
              aria-label={`${user.name}’s settings`}
            >
              <span className="initial" aria-hidden="true">
                {user.name.slice(0, 1).toUpperCase()}
              </span>
              <span className="account-name">{user.name}</span>
            </NavLink>
          )}
        </div>
      </header>
      {!watching && secureNotice}
      {!watching && asksNotice}
      {!guide && !watching && notice}
      <div className={settings ? "settings-layout" : "workspace"}>
        {settings && (
          <aside className="settings-index">
            <nav aria-label="Settings navigation" ref={index}>
              {settingsGroups
                .filter((group) => !group.admin || user.role === "admin")
                .map((group) => (
                  <div className="settings-group" key={group.label}>
                    <span className="settings-group-label">{group.label}</span>
                    {group.items
                      .filter(
                        (item) =>
                          (!item.requests || user.role !== "viewer") &&
                          (!item.admin || user.role === "admin"),
                      )
                      .map(({ to, label }) => (
                        <NavLink key={to} to={to} end>
                          {label}
                        </NavLink>
                      ))}
                  </div>
                ))}
            </nav>
            {signOut}
          </aside>
        )}
        <Outlet context={{ notice: guide ? notice : null }} />
      </div>
      <TvMini watching={watching} />
      {user.welcomed && (
        <nav className="tabbar" aria-label="Mobile navigation">
          {[
            ...navigation,
            { to: "/settings", label: "You", icon: CircleUser },
          ].map(({ to, label, icon: Icon }) => (
            <NavLink key={to} to={to} end={to === "/"}>
              <Icon size={22} strokeWidth={2} aria-hidden="true" />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
      )}
    </div>
  );
}
