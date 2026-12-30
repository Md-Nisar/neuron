import { memo, type ComponentProps } from "react";
import ReactMarkdown from "react-markdown";

/**
 * Model output is untrusted (ADR 0010, decision 7). This renders it as React elements only:
 * raw HTML in the text stays literal text, images are never loaded (an image URL is an
 * exfiltration channel), code is text, and only absolute http(s) and mailto links become
 * anchors, each opening in a new tab with its target shown next to the label.
 */
const ALLOWED_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);
const LABEL_LIMIT = 60;

function parseSafeUrl(href: string): URL | null {
  try {
    const url = new URL(href);
    return ALLOWED_PROTOCOLS.has(url.protocol) ? url : null;
  } catch {
    return null; // relative, protocol-relative and malformed URLs are not links
  }
}

/** Everything unsafe becomes an empty URL; the components below then render plain text. */
function urlTransform(href: string): string {
  return parseSafeUrl(href)?.href ?? "";
}

function linkTarget(url: URL): string {
  return (url.protocol === "mailto:" ? url.pathname : url.host).slice(0, LABEL_LIMIT);
}

function SafeLink({ href, children }: ComponentProps<"a">) {
  const url = href === undefined ? null : parseSafeUrl(href);
  if (url === null) return <span>{children}</span>;
  return (
    <>
      <a href={url.href} target="_blank" rel="noopener noreferrer nofollow">
        {children}
      </a>
      <span className="text-xs text-muted-foreground"> ({linkTarget(url)})</span>
    </>
  );
}

/** A link that cannot be clicked: its label and where it would go. */
function PlainLink({ href, children }: ComponentProps<"a">) {
  const url = href === undefined ? null : parseSafeUrl(href);
  return (
    <span>
      {children}
      {url !== null && ` (${linkTarget(url)})`}
    </span>
  );
}

function OmittedImage({ alt }: ComponentProps<"img">) {
  return (
    <span className="text-muted-foreground italic">
      [image not shown{alt === undefined || alt === "" ? "" : `: ${alt.slice(0, LABEL_LIMIT)}`}]
    </span>
  );
}

function ScrollableCodeBlock({ children, ...props }: ComponentProps<"pre">) {
  return (
    <pre tabIndex={0} aria-label="Code block" {...props}>
      {children}
    </pre>
  );
}

const COMPONENTS = { a: SafeLink, img: OmittedImage, pre: ScrollableCodeBlock };
const WITHOUT_LINKS = { ...COMPONENTS, a: PlainLink };

/**
 * Memoized: parsing is the costly part of a chat render, so a message is parsed again only when
 * its own text changes, not on every streamed token of another message or every keystroke.
 */
export const Markdown = memo(function Markdown({
  text,
  plainLinks = false,
}: Readonly<{ text: string; plainLinks?: boolean }>) {
  return (
    <div className="prose-chat">
      <ReactMarkdown
        urlTransform={urlTransform}
        components={plainLinks ? WITHOUT_LINKS : COMPONENTS}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
});
