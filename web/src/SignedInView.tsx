import {
  Building2,
  Library,
  LogOut,
  Menu,
  MessageSquare,
  Monitor,
  Moon,
  ShieldCheck,
  Sun,
  X,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { Logo } from "@/components/Logo";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ChatView } from "@/features/chat/ChatScreen";
import { displaySafe } from "@/features/chat/displaySafe";
import { useChat } from "@/features/chat/useChat";
import { DataScreen } from "@/features/data/DataScreen";
import { KnowledgeScreen } from "@/features/knowledge/KnowledgeScreen";
import { ThreadList } from "@/features/threads/ThreadList";
import {
  fetchIn,
  joinToken,
  lastWorkspace,
  listWorkspaces,
  rememberWorkspace,
  type Workspace,
} from "@/features/workspaces/api";
import { JoinDialog } from "@/features/workspaces/JoinDialog";
import { SourceTitles, titleLoader } from "@/features/datasources/SourceTitles";
import { MembersScreen } from "@/features/workspaces/MembersScreen";
import { ROLE_TEXT } from "@/features/workspaces/messages";
import { WorkspaceSwitcher } from "@/features/workspaces/WorkspaceSwitcher";
import type { UseAuth } from "@/lib/auth";
import { ApiError } from "@/lib/request";
import { useTheme, type ThemeChoice } from "@/lib/theme";
import { cn } from "@/lib/utils";

export interface SignedInViewProps {
  auth: Pick<UseAuth, "displayName" | "getAccessToken" | "sessionEnded" | "signOut">;
  apiUrl: string;
  maxChars: number;
}

type View = "chat" | "knowledge" | "data" | "company";
const TITLES: Record<Exclude<View, "chat">, string> = {
  knowledge: "Knowledge",
  data: "Your data",
  company: "Company",
};

const THEME: Record<ThemeChoice, { label: string; icon: ReactNode }> = {
  system: { label: "Theme: system", icon: <Monitor /> },
  light: { label: "Theme: light", icon: <Sun /> },
  dark: { label: "Theme: dark", icon: <Moon /> },
};

function NavButton({
  active,
  icon,
  children,
  onClick,
}: Readonly<{
  active: boolean;
  icon: ReactNode;
  children: string;
  onClick: () => void;
}>) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        "flex h-9 w-full items-center gap-2.5 rounded-md px-2.5 text-sm font-medium text-sidebar-foreground/80 transition-colors outline-none hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 [&_svg]:size-4 [&_svg]:shrink-0",
        active && "bg-sidebar-accent text-sidebar-accent-foreground",
      )}
    >
      {icon}
      {children}
    </button>
  );
}

/** How long to wait before asking again for the companies, after a failure that may pass. */
const LIST_RETRY_MS = 5_000;

/** How long a reload waits for the list before it opens the personal workspace instead. */
const REOPEN_MS = 5_000;

/**
 * Everything that exists only while someone is signed in. It is unmounted on sign-out, so one
 * person's messages and conversation list never survive into the next person's session. Nor do one
 * workspace's into another: the page is mounted anew for each (ADR 0023).
 */
export function SignedInView({ auth, apiUrl, maxChars }: Readonly<SignedInViewProps>) {
  const { getAccessToken, sessionEnded } = auth;
  const [listed, setWorkspaces] = useState<Workspace[] | null>(null);
  const [listFailed, setListFailed] = useState(false);
  const [current, setCurrent] = useState<Workspace | null>(null);
  const [switched, setSwitched] = useState(false);
  const [lost, setLost] = useState<string | null>(null);
  const [invitation, setInvitation] = useState(() => joinToken(window.location.hash));

  // A link opened while the app is already on screen changes only the fragment.
  useEffect(() => {
    const onHash = () => {
      setInvitation(joinToken(window.location.hash));
    };
    window.addEventListener("hashchange", onHash);
    return () => {
      window.removeEventListener("hashchange", onHash);
    };
  }, []);

  /** Also takes the token out of the address bar and this history entry. */
  function closeInvitation(token: string): void {
    if (joinToken(window.location.hash) !== token) return; // another link was opened meanwhile
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    setInvitation(null);
  }

  // After a reload, the company to open again. Nothing is shown until it is known whether the
  // person is still in it, so that nothing is typed into the wrong workspace.
  const [reopening, setReopening] = useState(lastWorkspace);
  useEffect(() => {
    if (reopening === null) return;
    const giveUp = setTimeout(() => {
      setReopening(null);
    }, REOPEN_MS);
    return () => {
      clearTimeout(giveUp);
    };
  }, [reopening]);

  const latest = useRef({ current, reopening });
  useLayoutEffect(() => {
    latest.current = { current, reopening };
  });

  const [reloads, setReloads] = useState(0);
  const [newRole, setNewRole] = useState<Workspace | null>(null);
  useEffect(() => {
    let mounted = true;
    let retry: ReturnType<typeof setTimeout> | undefined;
    const load = (): void => {
      listWorkspaces({ apiUrl, getAccessToken, onSessionEnded: sessionEnded }).then(
        (found) => {
          if (!mounted) return;
          setListFailed(false);
          setWorkspaces(found);
          const { current: before, reopening: last } = latest.current;
          setReopening(null);
          const now = found.find((place) => place.workspace_id === (before?.workspace_id ?? last));
          if (before === null && last !== null) {
            if (now === undefined) rememberWorkspace(null);
            else setCurrent(now);
          }
          if (before !== null && now !== undefined && now.role !== before.role) setNewRole(now);
          // Their role may have changed. A company that is gone says so at the next request.
          setCurrent(
            (now) => found.find((place) => place.workspace_id === now?.workspace_id) ?? now,
          );
        },
        (failure: unknown) => {
          // An older server, or a token without the scope: there is only the personal workspace.
          const passing =
            failure instanceof ApiError &&
            ["network", "rate_limited", "unavailable", "server_error"].includes(failure.kind);
          if (!mounted) return;
          setReopening(null);
          if (!passing) return;
          setListFailed(true);
          retry = setTimeout(
            load,
            Math.max(LIST_RETRY_MS, (failure.retryAfterSeconds ?? 0) * 1000),
          );
        },
      );
    };
    load();
    return () => {
      mounted = false;
      clearTimeout(retry);
    };
    // After a join too, so that an answer asked for before it is dropped.
  }, [apiUrl, getAccessToken, sessionEnded, reloads]);

  /** Go to a workspace the person chose. */
  function enter(next: Workspace | null): void {
    setCurrent(next);
    rememberWorkspace(next?.workspace_id ?? null);
    setSwitched(true);
    setLost(null);
    setNewRole(null);
  }

  // Half-written messages by workspace, so that a look elsewhere does not lose one.
  const [drafts] = useState(() => new Map<string, string>());

  /** Forget a company, and go home if the person is still in it: they may have switched since. */
  const forget = useCallback(
    (id: string) => {
      setWorkspaces((all) => all?.filter((place) => place.workspace_id !== id) ?? null);
      setCurrent((now) => (now?.workspace_id === id ? null : now));
      if (lastWorkspace() === id) rememberWorkspace(null);
      drafts.delete(id);
    },
    [drafts],
  );

  // By ID and name, so that a new role does not replace what the page is using.
  const currentId = current?.workspace_id;
  const currentName = current?.name ?? "";
  const currentFetch = useMemo(() => {
    if (currentId === undefined) return undefined;
    return fetchIn(
      currentId,
      () => {
        setLost(currentName);
        forget(currentId);
      },
      () => {
        setReloads((n) => n + 1);
      },
    );
  }, [currentId, currentName, forget]);

  // A company that is gone from the list stays until the next request says so.
  const workspaces = listed ?? [];
  const place = currentId ?? "personal";
  const places =
    current === null || workspaces.some((place) => place.workspace_id === currentId)
      ? workspaces
      : [...workspaces, current];

  return (
    <>
      {invitation !== null && (
        <JoinDialog
          key={invitation}
          deps={{ apiUrl, getAccessToken, onSessionEnded: sessionEnded }}
          token={invitation}
          onJoined={(joined) => {
            closeInvitation(invitation);
            setWorkspaces((all) => [
              ...(all ?? []).filter((place) => place.workspace_id !== joined.workspace_id),
              joined,
            ]);
            enter(joined);
            setReloads((n) => n + 1);
          }}
          onClose={() => {
            closeInvitation(invitation);
          }}
        />
      )}
      <p role="status" className="sr-only">
        {switched && `Workspace: ${current === null ? "Personal" : displaySafe(current.name)}`}
      </p>
      {reopening !== null ? (
        <main className="flex h-dvh items-center justify-center text-sm text-muted-foreground">
          <p role="status">Opening your company…</p>
        </main>
      ) : (
        <WorkspaceView
          key={place}
          auth={{
            ...auth,
            signOut: () => {
              rememberWorkspace(null);
              auth.signOut();
            },
          }}
          draft={drafts.get(place) ?? ""}
          onDraft={(text) => {
            drafts.set(place, text);
          }}
          apiUrl={apiUrl}
          maxChars={maxChars}
          fetch={currentFetch}
          workspace={current}
          switched={switched}
          onCompany={() => {
            setReloads((n) => n + 1);
          }}
          onLeft={() => {
            if (currentId !== undefined) forget(currentId);
            setSwitched(true);
          }}
          notice={
            <>
              {lost !== null && (
                <p role="alert" className="border-b bg-muted px-4 py-2 text-sm">
                  You no longer have access to {displaySafe(lost)}.{" "}
                  {current === null && "You are in your personal workspace."}
                </p>
              )}
              {newRole !== null && newRole.workspace_id === currentId && (
                <p role="status" className="border-b bg-muted px-4 py-2 text-sm">
                  Your role in {displaySafe(newRole.name)} is now {ROLE_TEXT[newRole.role].label}.
                </p>
              )}
              {listFailed && listed === null && current === null && (
                <p role="status" className="border-b bg-muted px-4 py-2 text-sm">
                  Your companies could not be loaded yet. You are in your personal workspace.
                </p>
              )}
            </>
          }
          switcher={
            places.length > 0 && (
              <WorkspaceSwitcher
                workspaces={places}
                current={current}
                focus={switched}
                onSwitch={enter}
              />
            )
          }
        />
      )}
    </>
  );
}

interface WorkspaceViewProps extends SignedInViewProps {
  /** Sends every request to the selected company; undefined in the personal workspace. */
  fetch: typeof fetch | undefined;
  workspace: Workspace | null;
  /** The person has just come here from another workspace. */
  switched: boolean;
  /** The person opened the Company page: their role may have changed. */
  onCompany: () => void;
  /** The person left the company. */
  onLeft: () => void;
  /** The message they were writing here, and where to keep it. */
  draft: string;
  onDraft: (text: string) => void;
  switcher: ReactNode;
  notice: ReactNode;
}

function WorkspaceView({
  auth,
  apiUrl,
  maxChars,
  fetch,
  workspace,
  switched,
  onCompany,
  onLeft,
  draft,
  onDraft,
  switcher,
  notice,
}: Readonly<WorkspaceViewProps>) {
  const [view, setView] = useState<View>("chat");
  const [refresh, setRefresh] = useState(0);
  const [drawer, setDrawer] = useState(false);
  const theme = useTheme();
  const chat = useChat({
    apiUrl,
    maxChars,
    getAccessToken: auth.getAccessToken,
    onSessionEnded: auth.sessionEnded,
    ...(fetch === undefined ? {} : { fetch }),
  });
  const wasRunning = useRef(false);
  const menuButton = useRef<HTMLButtonElement>(null);

  const main = useRef<HTMLElement>(null);

  // The switcher took focus unless it is in the closed drawer (small screens) or, with no company
  // left, not there.
  useEffect(() => {
    for (const place of [menuButton, main]) {
      if (switched && document.activeElement === document.body) place.current?.focus();
    }
  }, [switched]);

  // Dynamic page title per active view and company (WCAG 2.4.2).
  const companyName = workspace === null ? null : displaySafe(workspace.name);
  useEffect(() => {
    const parts = [view === "chat" ? null : TITLES[view], companyName, "neuron"];
    document.title = parts.filter((part) => part !== null).join(" | ");
  }, [view, companyName]);

  // A finished reply may have created or touched a conversation: reload the list.
  useEffect(() => {
    if (wasRunning.current && !chat.running) setRefresh((n) => n + 1);
    wasRunning.current = chat.running;
  }, [chat.running]);

  // On small screens the sidebar is a drawer: Escape closes it and focus goes back to the menu.
  useEffect(() => {
    if (!drawer) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setDrawer(false);
        menuButton.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [drawer]);

  const company = workspace?.name;
  // Stable while a reply streams, so the memoized conversation list and messages do not render
  // again for every token.
  const dataDeps = useMemo(
    () => ({
      apiUrl,
      getAccessToken: auth.getAccessToken,
      onSessionEnded: auth.sessionEnded,
      fetch,
      company,
    }),
    [apiUrl, auth.getAccessToken, auth.sessionEnded, fetch, company],
  );
  const loadTitle = useMemo(() => titleLoader(dataDeps), [dataDeps]);
  const latestChat = useRef(chat);
  useLayoutEffect(() => {
    latestChat.current = chat;
  });
  const openThread = useCallback((threadId: string) => {
    setView("chat");
    setDrawer(false);
    void latestChat.current.open(threadId);
  }, []);
  const threadDeleted = useCallback((threadId: string) => {
    if (latestChat.current.threadId === threadId) latestChat.current.newConversation();
  }, []);

  function show(next: View): void {
    setView(next);
    setDrawer(false);
  }

  const initial = auth.displayName?.trim().charAt(0).toUpperCase() ?? "";
  const menu = (
    <>
      <Button
        ref={menuButton}
        type="button"
        variant="ghost"
        size="icon-sm"
        className="md:hidden"
        aria-label="Open sidebar"
        aria-expanded={drawer}
        aria-controls="sidebar"
        onClick={() => {
          setDrawer(true);
        }}
      >
        <Menu />
      </Button>
      {/* The sidebar, which shows it otherwise, is closed on small screens. */}
      {switcher !== false && (
        <span className="min-w-0 truncate text-xs text-muted-foreground md:hidden">
          {workspace === null ? "Personal" : displaySafe(workspace.name)}
        </span>
      )}
    </>
  );

  return (
    <div className="flex h-dvh overflow-hidden bg-background">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-4 focus:py-2 focus:text-primary-foreground focus:shadow-md outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
      >
        Skip to main content
      </a>
      {/* Drawer backdrop (small screens only). */}
      <div
        aria-hidden="true"
        className={cn(
          "fixed inset-0 z-30 bg-black/40 backdrop-blur-[1px] transition-opacity md:hidden",
          drawer ? "opacity-100" : "pointer-events-none opacity-0",
        )}
        onClick={() => {
          setDrawer(false);
        }}
      />
      <aside
        id="sidebar"
        aria-label="Sidebar"
        className={cn(
          "fixed inset-y-0 left-0 z-40 flex w-72 shrink-0 flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground transition-[translate,visibility] duration-200 ease-out md:static md:visible md:translate-x-0",
          drawer ? "visible translate-x-0 shadow-xl" : "invisible -translate-x-full",
        )}
      >
        <div className="flex h-14 items-center gap-2.5 px-4">
          <Logo />
          <p className="text-lg font-semibold tracking-tight">neuron</p>
          {drawer && (
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              className="ml-auto md:hidden"
              aria-label="Close sidebar"
              onClick={() => {
                setDrawer(false);
                menuButton.current?.focus();
              }}
            >
              <X />
            </Button>
          )}
        </div>
        {switcher}
        <nav aria-label="Sections" className="space-y-0.5 px-2 pb-2">
          <NavButton
            active={view === "chat"}
            icon={<MessageSquare />}
            onClick={() => {
              show("chat");
            }}
          >
            Chat
          </NavButton>
          <NavButton
            active={view === "knowledge"}
            icon={<Library />}
            onClick={() => {
              show("knowledge");
            }}
          >
            Knowledge
          </NavButton>
          <NavButton
            active={view === "data"}
            icon={<ShieldCheck />}
            onClick={() => {
              show("data");
            }}
          >
            Your data
          </NavButton>
          {workspace !== null && (
            <NavButton
              active={view === "company"}
              icon={<Building2 />}
              onClick={() => {
                onCompany();
                show("company");
              }}
            >
              Company
            </NavButton>
          )}
        </nav>
        <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2 [scrollbar-width:thin]">
          <ThreadList
            deps={dataDeps}
            refresh={refresh}
            activeThreadId={chat.threadId}
            openDisabled={chat.running || chat.opening}
            onOpen={openThread}
            onDeleted={threadDeleted}
          />
        </div>
        <div className="flex items-center gap-2 border-t border-sidebar-border p-3">
          <span
            aria-hidden="true"
            className="flex size-8 shrink-0 items-center justify-center rounded-full bg-sidebar-accent text-sm font-medium"
          >
            {initial === "" ? "?" : initial}
          </span>
          <p className="line-clamp-2 min-w-0 flex-1 text-sm [overflow-wrap:anywhere]">
            Signed in{auth.displayName === null ? "" : ` as ${auth.displayName}`}.
          </p>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={THEME[theme.choice].label}
                onClick={theme.cycle}
              >
                {THEME[theme.choice].icon}
              </Button>
            </TooltipTrigger>
            <TooltipContent side="top">{THEME[theme.choice].label}</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label="Sign out"
                onClick={auth.signOut}
              >
                <LogOut />
              </Button>
            </TooltipTrigger>
            <TooltipContent side="top">Sign out</TooltipContent>
          </Tooltip>
        </div>
      </aside>
      <main
        id="main-content"
        ref={main}
        tabIndex={-1}
        inert={drawer ? true : undefined}
        className="flex min-w-0 flex-1 flex-col outline-none"
      >
        {notice}
        {/* The chat stays mounted (hidden) so a conversation in progress survives a visit to "Your data". */}
        <div hidden={view !== "chat"} className="min-h-0 flex-1">
          <h1 className="sr-only">Chat</h1>
          <SourceTitles value={loadTitle}>
            <ChatView
              chat={chat}
              maxChars={maxChars}
              savedDraft={draft}
              onDraft={onDraft}
              feedback={dataDeps}
              toolbarStart={view === "chat" ? menu : null}
              active={view === "chat"}
            />
          </SourceTitles>
        </div>
        {view !== "chat" && (
          <div className="flex min-h-0 flex-1 flex-col">
            <header className="flex h-14 shrink-0 items-center gap-2 border-b px-4">
              {menu}
              <h2 className="text-sm font-medium">{TITLES[view]}</h2>
            </header>
            <div className="relative flex-1 overflow-y-auto">
              {view === "data" ? (
                <DataScreen
                  deps={dataDeps}
                  onErased={auth.signOut}
                  workspace={switcher === false ? undefined : (workspace?.name ?? "Personal")}
                />
              ) : view === "company" && workspace !== null ? (
                <MembersScreen deps={dataDeps} workspace={workspace} onLeft={onLeft} />
              ) : (
                <KnowledgeScreen deps={dataDeps} />
              )}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
