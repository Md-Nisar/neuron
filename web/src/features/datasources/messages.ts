import { workspaceErrorText } from "@/features/workspaces/messages";
import { ApiError } from "@/lib/request";

/** A workspace's own source, as the gateway names it. An operator's never starts like this. */
export const isOwnSource = (sourceId: string): boolean => sourceId.startsWith("ws_");

/** Said wherever someone asks such a source (ADR 0024 decision 13). */
export const SEEN_BY_COMPANY =
  "Whoever runs this database can see what you ask it. A question can include things you wrote earlier in the same chat, so keep private things out of it.";

/** What went wrong and what to do next. Server text is never shown. */
export function dataSourceErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "data_source_wrong_login":
        return "The database refused the login. Check the user name, the password and the database name.";
      case "data_source_unreachable":
        return "The database could not be reached. Check the host and port, that it accepts connections from the internet, and that it uses TLS. A private address cannot be used.";
      case "data_source_certificate_not_trusted":
        return "The database's certificate is not trusted. Use the host name written in the certificate, or paste your provider's CA certificate.";
      case "data_source_login_can_write":
        return "This login can change data. Make a read-only login with the script on this page and use that one.";
      case "data_source_changed_meanwhile":
        return "Someone else changed this database's settings. Close this and open it again to see them.";
      case "data_source_password_needed":
        return "Type the password again: it is needed when the host, port, database, user or certificate changes.";
      case "data_source_no_tables":
        return "Choose at least one table with a column that is not hidden.";
      case "data_source_too_many_tests":
        return "Too many tries. Wait an hour, then try again.";
      case "data_source_too_many_sources":
        return "This workspace has as many databases as it can have. Delete one first.";
      case "data_source_not_found":
        return "This database is no longer connected here.";
      case "data_sources_disabled":
        return "Connecting a database is turned off for this service.";
      case "data_sources_unavailable":
        return "The service that talks to databases is not answering. Try again in a minute.";
      case "validation_error":
        return "Something in the form is not valid. Check the host, the port and the names.";
    }
  }
  return workspaceErrorText(error);
}
