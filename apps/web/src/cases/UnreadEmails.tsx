import { call, type UnreadEmail } from "../api";
import { count, day } from "../format";
import { useAction } from "../useApi";

/** Emails in which no rule recognised a disruption. A person decides, so that none is missed. */
export function UnreadEmails(props: {
  emails: UnreadEmail[];
  onReport: (email: UnreadEmail) => void;
  onChanged: () => void;
}) {
  const { busy, error, run } = useAction();
  if (props.emails.length === 0) return null;
  const several = props.emails.length > 1;
  return (
    <details className="unread">
      <summary>
        {count(props.emails.length, "email")} {several ? "were" : "was"} not understood. Does{" "}
        {several ? "one of them" : "it"} report a disruption?
      </summary>
      {error && <p className="problem">{error}</p>}
      <ul>
        {props.emails.map((email) => (
          <li key={email.id}>
            <div>
              <strong>{email.title}</strong> <small>{day(email.received_at)}</small>
              <p>{email.text}</p>
            </div>
            <div className="actions">
              <button onClick={() => props.onReport(email)}>Report a disruption</button>
              <button
                className="quiet"
                disabled={busy !== null}
                onClick={() =>
                  void run(email.id, async () => {
                    await call("POST", `/emails/${email.id}/set-aside`);
                    props.onChanged();
                  })
                }
              >
                Not a disruption
              </button>
            </div>
          </li>
        ))}
      </ul>
    </details>
  );
}
