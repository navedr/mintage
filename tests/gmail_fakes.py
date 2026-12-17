"""An in-memory Google for service, tool and admin tests."""

from mintage.gmail import mime
from mintage.gmail.gateway import GoogleError, NeedsReconnect, Unauthorized


def gmsg(mid, *, thread=None, subject="Hello", frm="A <a@x.com>", ts=1_700_000_000_000,
         body="body text", attachments=(), labels=("INBOX",)):
    """A Gmail `format=full` message. attachments: (part_id, filename, mime, bytes)."""
    parts = [{"partId": "0", "mimeType": "text/plain", "filename": "",
              "headers": [{"name": "Content-Type", "value": "text/plain; charset=utf-8"}],
              "body": {"size": len(body), "data": mime.b64url(body.encode())}}]
    for part_id, filename, mime_type, data in attachments:
        parts.append({"partId": part_id, "mimeType": mime_type, "filename": filename,
                      "headers": [{"name": "Content-Type", "value": mime_type}],
                      "body": {"size": len(data), "attachmentId": f"att-{mid}-{part_id}"}})
    return {"id": mid, "threadId": thread or mid, "labelIds": list(labels),
            "snippet": body[:40], "internalDate": str(ts),
            "payload": {"partId": "", "mimeType": "multipart/mixed", "filename": "",
                        "headers": [{"name": "From", "value": frm},
                                    {"name": "To", "value": "me@example.com"},
                                    {"name": "Subject", "value": subject}],
                        "parts": parts},
            "_data": {f"att-{mid}-{p}": d for p, _, _, d in attachments}}


class FakeGoogle:
    def __init__(self):
        self.mailboxes: dict[str, list[dict]] = {}   # refresh token -> messages, newest first
        self.revoked: set[str] = set()
        self.down: set[str] = set()                  # refresh tokens whose Gmail calls fail
        self.unauthorized_once: set[str] = set()
        self.refreshes = 0
        self.calls: list[str] = []
        # OAuth side, for the admin tests
        self.grant = {"access_token": "at-new", "refresh_token": "rt-new",
                      "scope": "https://www.googleapis.com/auth/gmail.readonly openid "
                               "https://www.googleapis.com/auth/userinfo.email"}
        self.email = "me@example.com"
        self.exchanged: list[dict] = []
        self.revoked_tokens: list[str] = []

    # OAuth
    def authorize_url(self, *, state, code_challenge, redirect_uri):
        return f"https://accounts.google.com/auth?state={state}&cc={code_challenge}"

    def exchange_code(self, *, code, code_verifier, redirect_uri):
        if code == "bad":
            raise GoogleError("invalid_grant", 400)
        self.exchanged.append({"code": code, "verifier": code_verifier,
                               "redirect_uri": redirect_uri})
        return dict(self.grant)

    def login_url(self, *, state, code_challenge, redirect_uri):
        return f"https://accounts.google.com/login?state={state}&redirect_uri={redirect_uri}"

    def login_email(self, *, code, code_verifier, redirect_uri):
        if code == "bad":
            raise GoogleError("invalid_grant", 400)
        self.exchanged.append({"code": code, "verifier": code_verifier,
                               "redirect_uri": redirect_uri})
        return self.email

    def userinfo_email(self, access_token):
        return self.email

    def revoke(self, token):
        self.revoked_tokens.append(token)
        return True

    def refresh(self, refresh_token):
        self.refreshes += 1
        if refresh_token in self.revoked:
            raise NeedsReconnect("invalid_grant", 400)
        return f"at:{refresh_token}", 3600.0

    # Gmail
    def _box(self, token):
        rt = token.removeprefix("at:")
        if rt in self.down:
            raise GoogleError("http_503", 503)
        if rt in self.unauthorized_once:
            self.unauthorized_once.discard(rt)
            raise Unauthorized("unauthorized", 401)
        return self.mailboxes.setdefault(rt, [])

    def list_messages(self, token, *, query, max_results, page_token=None):
        self.calls.append("list")
        hits = [m for m in self._box(token) if query.lower() in m["payload"]["headers"][2]
                ["value"].lower() or query == "*"]
        start = int(page_token or 0)
        page = hits[start:start + max_results]
        out = {"messages": [{"id": m["id"], "threadId": m["threadId"]} for m in page]}
        if start + max_results < len(hits):
            out["nextPageToken"] = str(start + max_results)
        return out

    def get_message(self, token, message_id, *, fmt):
        self.calls.append(f"get:{fmt}")
        for m in self._box(token):
            if m["id"] == message_id:
                if fmt == "metadata":
                    payload = {"headers": m["payload"]["headers"]}
                    return {**{k: v for k, v in m.items() if k != "_data"}, "payload": payload}
                return {k: v for k, v in m.items() if k != "_data"}
        raise GoogleError("not_found", 404)

    def get_thread(self, token, thread_id):
        msgs = [m for m in self._box(token) if m["threadId"] == thread_id]
        if not msgs:
            raise GoogleError("not_found", 404)
        msgs = sorted(msgs, key=lambda m: int(m["internalDate"]))
        return {"id": thread_id, "messages": [{k: v for k, v in m.items() if k != "_data"}
                                              for m in msgs]}

    def list_labels(self, token):
        self._box(token)
        return {"labels": [{"id": "INBOX"}, {"id": "Label_1"}]}

    def get_label(self, token, label_id):
        names = {"INBOX": ("INBOX", "system"), "Label_1": ("Receipts", "user")}
        name, kind = names[label_id]
        return {"id": label_id, "name": name, "type": kind, "messagesUnread": 2,
                "messagesTotal": 10}

    def get_attachment(self, token, message_id, attachment_id):
        self.calls.append("attachment")
        for m in self._box(token):
            if m["id"] == message_id and attachment_id in m["_data"]:
                return {"data": mime.b64url(m["_data"][attachment_id])}
        raise GoogleError("not_found", 404)
