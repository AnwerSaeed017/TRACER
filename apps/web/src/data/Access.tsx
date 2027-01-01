import { useState } from "react";
import { call, type Connection } from "../api";
import { day } from "../format";
import { useAction, useApi } from "../useApi";

/** Which programs may bring data in, and a token for another one. They can do nothing else. */
export function Access({ name }: { name: string }) {
  const { data, reload } = useApi<Connection[]>("/connections");
  const { busy, error, run } = useAction();
  const [token, setToken] = useState<string | null>(null);
  return (
    <>
      {data && data.length > 0 && (
        <ul className="plain">
          {data.map((c) => (
            <li key={c.id}>
              {c.name}, valid until {day(c.expires_at)} {new Date(c.expires_at).getFullYear()}{" "}
              <button
                className="link"
                disabled={busy !== null}
                onClick={() =>
                  void run("end", async () => {
                    await call("DELETE", `/connections/${c.id}`);
                    setToken(null); // it may be the one that has just ended
                    await reload();
                  })
                }
              >
                End access
              </button>
            </li>
          ))}
        </ul>
      )}
      {token ? (
        <p className="note" role="status">
          Copy this token into the program now. It is not shown again: <code>{token}</code>
        </p>
      ) : (
        <form
          className="inline"
          onSubmit={(event) => {
            event.preventDefault();
            const called = String(new FormData(event.currentTarget).get("name"));
            void run("connect", async () => {
              setToken((await call<{ token: string }>("POST", "/connections", { name: called })).token);
              await reload();
            });
          }}
        >
          <label>
            Name of the program
            <input name="name" required maxLength={100} defaultValue={name} />
          </label>
          <button disabled={busy !== null}>Create a token</button>
        </form>
      )}
      {error && <p className="problem">{error}</p>}
    </>
  );
}
