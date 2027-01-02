import {
  ArrowUp,
  Calculator,
  CircleAlert,
  Clock,
  Lightbulb,
  LoaderCircle,
  PenLine,
  RotateCcw,
  ShieldAlert,
  Square,
  SquarePen,
} from "lucide-react";
import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ClipboardEvent,
  type KeyboardEvent,
  type ReactNode,
  type SubmitEvent,
} from "react";

import { Logo } from "@/components/Logo";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { DataDeps } from "@/features/data/api";
import type { Decision } from "@/lib/stream";
import { cn } from "@/lib/utils";

import { ApprovalCard } from "./ApprovalCard";
import { answersToPastes, type ChatMessage } from "./chatState";
import { displaySafe } from "./displaySafe";
import { FeedbackBar } from "./FeedbackBar";
import { characterCount, checkDraft, isLongPaste, type DraftProblem } from "./limits";
import { KnowledgePicker } from "./KnowledgePicker";
import { Markdown } from "./Markdown";
import { MessageActions } from "./MessageActions";
import { DataCards } from "./DataCards";
import { PastedText } from "./PastedText";
import { Sources } from "./Sources";
import { Steps } from "./Steps";
import { TableCards } from "./TableCards";
import { draftProblemText, failureText, openFailureText } from "./messages";
import { useChat, type ChatDeps } from "./useChat";

const SKIPPED_TEXT = {
  pending: "Waiting for approval",
  rejected: "You rejected",
  failed: "Could not run",
} as const;

/** Starting points for an empty conversation. They only fill the composer; nothing is sent. */
const SUGGESTIONS = [
  { icon: Calculator, text: "What is 18% of 2,450?" },
  { icon: Clock, text: "What time is it in Tokyo right now?" },
  { icon: Lightbulb, text: "Explain how a bearer token is verified, in simple terms." },
  { icon: PenLine, text: "Draft a short, polite follow-up email after a meeting." },
] as const;

/** Distance from the bottom (px) within which the view keeps following a streaming answer. */
const FOLLOW_SLACK = 96;

/** What is needed to rate an answer; without it the chat shows no rating buttons. */
export interface FeedbackTarget {
  deps: DataDeps;
  threadId: string | null;
}

function AssistantAvatar() {
  return <Logo className="mt-0.5 size-7 rounded-full" />;
}

function Thinking() {
  return (
    <p className="flex h-7 items-center gap-2 text-sm text-muted-foreground">
      <span aria-hidden="true" className="flex gap-1">
        {[0, 150, 300].map((delay) => (
          <span
            key={delay}
            className="size-1.5 animate-bounce rounded-full bg-current"
            style={{ animationDelay: `${String(delay)}ms` }}
          />
        ))}
      </span>
      <span>Thinking…</span>
    </p>
  );
}

/**
 * `transition-none`: `duration-300` is for the entrance, but would also animate the gap that the
 * next message adds below this one, after the view has scrolled to the end.
 *
 * Memoized, with stable props from `ChatView`: while a reply streams, only that reply's message
 * renders again, not every message above it.
 */
const MessageView = memo(function MessageView({
  message,
  answersPaste,
  onDecide,
  feedback,
}: Readonly<{
  message: ChatMessage;
  answersPaste: boolean;
  onDecide: (messageId: string, decision: Decision) => void;
  feedback: FeedbackTarget | undefined;
}>) {
  if (message.role === "user") {
    return (
      <li className="flex animate-in flex-col items-end gap-2 transition-none duration-300 fade-in-0 slide-in-from-bottom-1">
        {message.pastedText !== null && (
          <div className="max-w-[85%]">
            <PastedText text={message.pastedText} />
          </div>
        )}
        <div className="max-w-[85%] rounded-2xl rounded-br-md bg-secondary px-4 py-2.5 text-secondary-foreground">
          <p className="sr-only">You</p>
          <p className="text-[0.9375rem] leading-7 break-words whitespace-pre-wrap">
            {message.text}
          </p>
        </div>
      </li>
    );
  }
  const finished = message.status === "done" && message.text !== "";
  // Before the answer starts; again after the server withdrew a set-aside answer.
  const working = message.status === "streaming" && message.text === "";
  return (
    <li className="flex animate-in gap-3 transition-none duration-300 fade-in-0">
      <AssistantAvatar />
      <div className="min-w-0 flex-1 space-y-3">
        <p className="sr-only">neuron</p>
        <Steps toolCalls={message.toolCalls} working={working} />
        {message.text !== "" && <Markdown text={message.text} plainLinks={message.plainLinks} />}
        {finished && message.plainLinks && /https?:|mailto:/i.test(message.text) && (
          <p className="text-xs text-muted-foreground">
            Links are shown as text, because this chat has read a connected database and other
            things.
          </p>
        )}
        {/* The app's words, not the model's: an instruction in the paste may have taken over. */}
        {answersPaste && message.text !== "" && (
          <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
            <ShieldAlert aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
            <span>
              This answer is based on text you pasted. Check any links or requests before acting on
              them.
            </span>
          </p>
        )}
        {working && message.toolCalls.length === 0 && <Thinking />}
        <Sources citations={message.citations} grounded={message.grounded} deps={feedback?.deps} />
        <TableCards citations={message.citations} />
        <DataCards citations={message.dataCitations} numbersUnmatched={message.numbersUnmatched} />
        {message.skipped.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {message.skipped.map((tool, index) => (
              <Badge
                key={index}
                variant="outline"
                className="font-normal text-muted-foreground whitespace-normal"
              >
                <ShieldAlert aria-hidden="true" />
                <span>
                  {SKIPPED_TEXT[tool.why]}: {displaySafe(tool.name)}
                </span>
              </Badge>
            ))}
          </div>
        )}
        {message.status === "stopped" && <p className="text-xs text-muted-foreground">Stopped.</p>}
        {message.approval !== null && (
          <ApprovalCard
            approval={message.approval}
            onDecide={(decision) => {
              onDecide(message.id, decision);
            }}
          />
        )}
        {message.status === "failed" && message.failure !== null && (
          <Alert variant="destructive" role="alert">
            <CircleAlert aria-hidden="true" />
            <AlertDescription>{failureText(message.failure)}</AlertDescription>
          </Alert>
        )}
        {feedback !== undefined && finished && (
          <MessageActions text={message.text}>
            {feedback.threadId !== null && message.runId !== null && (
              <FeedbackBar
                deps={feedback.deps}
                threadId={feedback.threadId}
                runId={message.runId}
              />
            )}
          </MessageActions>
        )}
      </div>
    </li>
  );
});

/** Above the composer while the conversation is empty. */
function Greeting() {
  return (
    <div className="flex flex-1 animate-in flex-col items-center justify-end pt-10 pb-8 text-center duration-500 fade-in-0">
      <Logo className="size-11 rounded-xl" />
      <p className="mt-5 text-2xl font-semibold tracking-tight">How can I help today?</p>
      <p className="mt-2 max-w-sm text-sm text-balance text-muted-foreground">
        Ask a question, or start from one of the ideas below.
      </p>
    </div>
  );
}

/**
 * Below the composer while the conversation is empty, so the composer sits in the middle of the
 * page and stays next after "New conversation" in the tab order.
 */
function Suggestions({ onPick }: Readonly<{ onPick: (text: string) => void }>) {
  return (
    <div className="flex-1 animate-in px-4 pt-2 pb-6 duration-500 fade-in-0">
      <div className="mx-auto grid w-full max-w-3xl gap-2 sm:grid-cols-2">
        {SUGGESTIONS.map(({ icon: Icon, text }) => (
          <button
            key={text}
            type="button"
            onClick={() => {
              onPick(text);
            }}
            className="group flex items-start gap-3 rounded-xl border bg-card p-3.5 text-left text-sm shadow-xs transition-all outline-none hover:-translate-y-px hover:border-foreground/15 hover:shadow-sm focus-visible:ring-[3px] focus-visible:ring-ring/50"
          >
            <Icon
              aria-hidden="true"
              className="mt-0.5 size-4 shrink-0 text-muted-foreground transition-colors group-hover:text-brand"
            />
            <span>{text}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

export type Chat = ReturnType<typeof useChat>;

/** The conversation with its own chat state (the page owns it when other panels need it). */
export function ChatScreen(deps: Readonly<ChatDeps>) {
  return <ChatView chat={useChat(deps)} maxChars={deps.maxChars} />;
}

export function ChatView({
  chat,
  maxChars,
  feedback,
  toolbarStart,
  active = true,
  savedDraft = "",
  onDraft,
}: Readonly<{
  chat: Chat;
  maxChars: number;
  feedback?: DataDeps;
  /** Shown at the start of the conversation's toolbar (the page's menu button). */
  toolbarStart?: ReactNode;
  /** False while another screen covers the chat (it stays mounted). */
  active?: boolean;
  /** What the message box starts with, and who hears of each change to it. */
  savedDraft?: string;
  onDraft?: (text: string) => void;
}>) {
  const [draft, setDraft] = useState(savedDraft);
  useEffect(() => {
    onDraft?.(draft);
    // Only a new draft counts, not a new function.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft]);
  const [problem, setProblem] = useState<DraftProblem | null>(null);
  // Each long paste is an item of its own, so moving one into the message moves only that one.
  const [pastes, setPastes] = useState<{ id: string; text: string }[]>([]);
  const pasted = pastes.length === 0 ? null : pastes.map((paste) => paste.text).join("\n\n");
  const count = characterCount(draft.trim() + (pasted ?? ""));
  // An opening conversation replaces what is shown when it arrives, a new turn included.
  const busy = chat.running || chat.opening;
  const blocked = busy || draft.trim() === "";
  const composer = useRef<HTMLTextAreaElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const following = useRef(true);
  /** Where the view was last put to show the newest text. */
  const followedTo = useRef(0);
  /** Whether the reader has used the conversation since it last changed. */
  const touched = useRef(false);
  const wasRunning = useRef(false);
  const toPastes = answersToPastes(chat.messages);
  const empty = chat.messages.length === 0 && !chat.opening;
  // Stable across renders, so a memoized message renders again only when it changes itself.
  const decide = useRef(chat.decide);
  useLayoutEffect(() => {
    decide.current = chat.decide;
  });
  const onDecide = useCallback((messageId: string, decision: Decision) => {
    void decide.current(messageId, decision);
  }, []);
  const feedbackTarget = useMemo(
    () => (feedback === undefined ? undefined : { deps: feedback, threadId: chat.threadId }),
    [feedback, chat.threadId],
  );

  // When a reply ends, the Stop button (or a decided approval's buttons) disappears and keyboard
  // focus would fall to the page. Return it to the composer, unless focus has gone somewhere
  // deliberate (the approval card takes it first when it appears).
  useEffect(() => {
    if (wasRunning.current && !chat.running) {
      const active = document.activeElement;
      if (active === null || active === document.body) composer.current?.focus();
    }
    wasRunning.current = chat.running;
  }, [chat.running]);

  // An opened conversation is ready to continue: put the cursor in the composer. (A pending
  // approval card takes focus itself when it arrives, a moment later.)
  useEffect(() => {
    if (chat.openedAt > 0) composer.current?.focus();
  }, [chat.openedAt]);

  // An opened conversation starts at its newest message, wherever the last one was scrolled to.
  // A layout effect declared before the one below, so it applies in the same commit.
  useLayoutEffect(() => {
    following.current = true;
  }, [chat.openedAt]);

  // Keep the newest text in view while it streams, unless the reader has scrolled up.
  useLayoutEffect(() => {
    touched.current = false;
    const node = scroller.current;
    if (node === null || !following.current) return;
    node.scrollTop = node.scrollHeight;
    followedTo.current = node.scrollTop;
  }, [chat.messages]);

  // A chart is drawn after its message is shown, and makes it taller: scroll on, but not past the
  // message's first line. What the reader opens in an answer makes it taller too, but must not
  // move away from the pointer.
  useEffect(() => {
    if (content.current === null) return undefined;
    const observer = new ResizeObserver(() => {
      const node = scroller.current;
      const newest = list.current?.lastElementChild;
      if (node === null || !newest || touched.current || !following.current) return;
      const above = newest.getBoundingClientRect().top - node.getBoundingClientRect().top;
      if (above > 0) node.scrollTop += above;
      followedTo.current = node.scrollTop;
    });
    observer.observe(content.current);
    return () => {
      observer.disconnect();
    };
  }, []);

  async function submit(): Promise<void> {
    const found = checkDraft(draft, maxChars, pasted).problem;
    setProblem(found);
    if (found !== null || busy) return;
    setDraft("");
    setPastes([]);
    following.current = true;
    // Clicking Send disables it while the reply streams: keep the user in the composer.
    composer.current?.focus();
    await chat.send(draft, pasted);
  }

  function onSubmit(event: SubmitEvent): void {
    event.preventDefault();
    void submit();
  }

  /** A long paste is probably someone else's text: keep it apart, so it is sent as data. */
  function onPaste(event: ClipboardEvent<HTMLTextAreaElement>): void {
    // As a textarea would store it.
    const text = event.clipboardData.getData("text/plain").replace(/\r\n?/g, "\n");
    if (!isLongPaste(text)) return;
    event.preventDefault();
    const { selectionStart, selectionEnd } = event.currentTarget;
    setDraft(draft.slice(0, selectionStart) + draft.slice(selectionEnd)); // a paste replaces it
    setPastes([...pastes, { id: crypto.randomUUID(), text: text.trim() }]);
    setProblem(null);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>): void {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing &&
      // eslint-disable-next-line @typescript-eslint/no-deprecated -- Safari IME bug 165004 sets keyCode 229 on confirming Enter
      event.keyCode !== 229
    ) {
      event.preventDefault();
      void submit();
    }
  }

  return (
    <section aria-label="Conversation" className="flex h-full min-h-0 flex-col">
      <header className="flex h-14 shrink-0 items-center gap-2 px-4">
        {toolbarStart}
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="ml-auto text-muted-foreground"
          onClick={() => {
            chat.newConversation();
            following.current = true;
            composer.current?.focus();
          }}
        >
          <SquarePen />
          New conversation
        </Button>
      </header>
      <div
        ref={scroller}
        className="relative flex min-h-0 flex-1 flex-col overflow-y-auto [scrollbar-gutter:stable]"
        onScroll={(event) => {
          const node = event.currentTarget;
          // This event comes a moment after the view was moved to the newest text. The content may
          // have grown since, and the browser moves the view down with text that is pushed down:
          // only a move up is the reader's.
          following.current =
            (following.current && node.scrollTop >= followedTo.current) ||
            node.scrollHeight - node.scrollTop - node.clientHeight < FOLLOW_SLACK;
        }}
        onClick={() => {
          touched.current = true;
        }}
      >
        <div ref={content} className="mx-auto flex w-full max-w-3xl flex-1 flex-col px-4 pb-6">
          {chat.opening && (
            <p className="flex items-center gap-2 py-4 text-sm text-muted-foreground">
              <LoaderCircle aria-hidden="true" className="size-4 animate-spin" />
              Opening conversation…
            </p>
          )}
          {chat.openFailure !== null && (
            <Alert variant="destructive" role="alert" className="my-4">
              <CircleAlert aria-hidden="true" />
              <AlertDescription>{openFailureText(chat.openFailure)}</AlertDescription>
            </Alert>
          )}
          {chat.earlierHidden && (
            <p className="py-3 text-center text-xs text-muted-foreground">
              Earlier messages are not shown.
            </p>
          )}
          {empty && <Greeting />}
          <div
            role="log"
            aria-label="Messages"
            aria-live="polite"
            className={cn(empty && "sr-only")}
          >
            <ul ref={list} className="space-y-8 pt-2">
              {chat.messages.map((message) => (
                <MessageView
                  key={message.id}
                  message={message}
                  answersPaste={toPastes.has(message.id)}
                  onDecide={onDecide}
                  feedback={feedbackTarget}
                />
              ))}
            </ul>
          </div>
        </div>
      </div>
      <div className={cn("shrink-0 px-4", empty ? "pb-2" : "pb-4")}>
        <form onSubmit={onSubmit} className="mx-auto w-full max-w-3xl">
          <div
            className={cn(
              "rounded-2xl border bg-card shadow-sm transition-[border-color,box-shadow] focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/30",
              problem !== null && "border-destructive",
            )}
          >
            {pastes.length > 0 && (
              <div className="space-y-2 px-3 pt-3">
                {pastes.map(({ id, text }) => {
                  const drop = () => {
                    setPastes(pastes.filter((other) => other.id !== id));
                    setProblem(null);
                    composer.current?.focus();
                  };
                  return (
                    <PastedText
                      key={id}
                      text={text}
                      onRemove={drop}
                      onMoveToMessage={() => {
                        setDraft(draft.trim() === "" ? text : `${draft}\n\n${text}`);
                        drop();
                      }}
                    />
                  );
                })}
              </div>
            )}
            <label htmlFor="message" className="sr-only">
              Message
            </label>
            <Textarea
              id="message"
              ref={composer}
              value={draft}
              rows={1}
              placeholder={
                pasted === null ? "Message neuron…" : "What should neuron do with the pasted text?"
              }
              className="max-h-52 min-h-14 resize-none border-0 bg-transparent px-4 pt-3.5 pb-1 text-[0.9375rem] shadow-none focus-visible:ring-0 dark:bg-transparent"
              aria-describedby="message-count"
              aria-invalid={problem !== null || undefined}
              onChange={(event) => {
                setDraft(event.target.value);
                setProblem(null);
              }}
              onKeyDown={onKeyDown}
              onPaste={onPaste}
            />
            <div className="flex flex-wrap items-center gap-2 px-3 pb-3">
              {feedback !== undefined && (
                <KnowledgePicker
                  deps={feedback}
                  selected={chat.knowledgeBaseIds}
                  onChange={chat.setKnowledgeBaseIds}
                  active={active}
                />
              )}
              <p
                id="message-count"
                className={cn(
                  "text-xs tabular-nums text-muted-foreground",
                  count > maxChars && "text-destructive",
                )}
              >
                {count} / {maxChars}
              </p>
              <div className="ml-auto flex items-center gap-1.5">
                {chat.canRetry && (
                  <Button type="button" variant="ghost" size="sm" onClick={() => void chat.retry()}>
                    <RotateCcw />
                    Retry
                  </Button>
                )}
                {chat.running && (
                  <Button
                    type="button"
                    variant="outline"
                    size="icon-sm"
                    className="rounded-full"
                    aria-label="Stop"
                    title="Stop"
                    onClick={chat.stop}
                  >
                    <Square className="size-3 fill-current" />
                  </Button>
                )}
                <Button
                  type="submit"
                  size="icon-sm"
                  className="rounded-full"
                  aria-label="Send"
                  title="Send (Enter)"
                  disabled={blocked}
                >
                  <ArrowUp />
                </Button>
              </div>
            </div>
          </div>
          {problem !== null && (
            <p role="alert" className="mt-2 px-1 text-sm text-destructive">
              {draftProblemText(problem, maxChars)}
            </p>
          )}
          <p className="mt-2 hidden text-center text-xs text-muted-foreground sm:block">
            Enter to send, Shift + Enter for a new line. neuron can make mistakes; check important
            answers.
          </p>
        </form>
      </div>
      {empty && (
        <Suggestions
          onPick={(text) => {
            setDraft(text);
            setProblem(null);
            composer.current?.focus();
          }}
        />
      )}
    </section>
  );
}
