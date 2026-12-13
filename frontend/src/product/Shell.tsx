import { useEffect, useRef, useState } from "react";
import {
  NavLink,
  Link,
  Outlet,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { Tv, CircleUser, LogOut, Library, ListChecks } from "lucide-react";
import { post, type User } from "./api";
import { ErrorNote, forgetRemembered, sectionOf, useSpatialNavigation, type Section } from "./ui";
import { Logotype } from "./Brand";
import AddPhone from "./PhoneSignIn";
import { openSecurely, secureElsewhere } from "./secure";
import TvMini from "./TvMini";

const SECURE_NOTE = "sparrow.secure-note";

/** Tonight is the person's own, with search on it; Your list is what they've
 *  marked; Library is everything here plus their list. */
const tabs: { to: Section; label: string; icon: typeof Tv }[] = [
  { to: "/", label: "Tonight", icon: Tv },
  { to: "/your-list", label: "Your list", icon: ListChecks },
  { to: "/library", label: "Library", icon: Library },
];
/** `requests`: only for people who can request (viewers don't follow titles). */
const settingsGroups: {
  label: string;
  admin: boolean;
  items: { to: string; label: string; requests?: boolean }[];
}[] = [
  {
    label: "You",
    admin: false,
    items: [
      { to: "/settings", label: "Preferences" },
      { to: "/settings/following", label: "Following", requests: true },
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
  "/": "Tonight",
  "/your-list": "Your list",
  "/library": "Library",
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
      forgetRemembered();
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
  // Tonight, Your list and the Library share the band under the top bar.
  const library = pathname === "/library" || pathname === "/your-list";
  // A page inside a place (a title, a request) keeps that place underlined:
  // the last of the three it came from.
  const [section, setSection] = useState<Section | null>(() => sectionOf(pathname) || "/");
  useEffect(() => {
    const here = sectionOf(pathname);
    if (here) setSection(here);
    else if (pathname.startsWith("/settings") || pathname === "/setup") setSection(null);
  }, [pathname]);
  const inside = !sectionOf(pathname) && !settings;
  const navClass = (to: Section) => ({ isActive }: { isActive: boolean }) =>
    isActive || (inside && section === to) ? "active" : "";
  // Search lives on the page now (Tonight's under the date, the Library's in
  // its own toolbar), not in the top bar.
  const searchSlot: HTMLElement | null = null;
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
        // This page's search (the Library's), else Tonight's.
        const here = document.querySelector<HTMLElement>("[data-search]");
        if (here) {
          here.focus();
          return;
        }
        navigate("/");
        window.setTimeout(
          () => document.querySelector<HTMLElement>("[data-search]")?.focus(),
          50,
        );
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
      className={`app ${watching ? "on-air" : ""} ${guide || (library && user.welcomed) ? "on-guide" : ""}`}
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
            <nav className="primary-nav" aria-label="Main">
              {tabs.map(({ to, label }) => (
                <NavLink key={to} to={to} end={to === "/"} className={navClass(to)}>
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
                      .filter((item) => !item.requests || user.role !== "viewer")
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
        <Outlet context={{ notice: guide ? notice : null, searchSlot }} />
      </div>
      <TvMini watching={watching} />
      {user.welcomed && (
        <nav className="tabbar" aria-label="Mobile navigation">
          {tabs.map(({ to, label, icon: Icon }) => (
            <NavLink key={to} to={to} end={to === "/"} className={navClass(to)}>
              <Icon size={22} strokeWidth={2} aria-hidden="true" />
              <span>{label}</span>
            </NavLink>
          ))}
          <NavLink to="/settings">
            <CircleUser size={22} strokeWidth={2} aria-hidden="true" />
            <span>You</span>
          </NavLink>
        </nav>
      )}
    </div>
  );
}
