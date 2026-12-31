// Settings of an installation that exists only for these tests: node e2e/environment.mjs
// Every scenario has a company of its own, so that no plan uses up another one's goods.
import { randomBytes } from "node:crypto";
import { writeFileSync } from "node:fs";

export const COMPANIES = Object.fromEntries(
  [
    "port", "supplier", "delay", "quality", "capacity", "overlap", "email", "refusal",
    "two_people", "by_hand", "admin", "viewer", "phone", "sign_on", "faults", "demo", "unclear",
  ].map((name, i) => [name, `0e2e0000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`]),
);

if (process.argv[1]?.endsWith("environment.mjs")) {
  const secret = () => randomBytes(24).toString("hex");
  const simulator = secret();
  const hook = secret();
  const connected = Object.entries(COMPANIES).filter(([name]) => name !== "by_hand");
  const [client, password] = [secret(), secret()];
  const settings = {
    COMPOSE_FILE: "compose.yaml:apps/web/e2e/compose.yaml",
    COMPOSE_PATH_SEPARATOR: ":",
    COMPOSE_PROJECT_NAME: "tracer-e2e",
    PUBLISHED_PORT: 8001,
    POSTGRES_PASSWORD: secret(),
    SIMULATOR_TOKEN: simulator,
    HOOK_SECRET: hook,
    DEMO_TENANT: COMPANIES.demo,
    KEYCLOAK_PASSWORD: password,
    IDENTITY_PROVIDERS: JSON.stringify([
      {
        name: "acme",
        label: "Acme",
        tenant_id: COMPANIES.sign_on,
        issuer: "http://keycloak:8080/realms/acme",
        client_id: "tracer",
        client_secret: client,
        roles: { "tracer-approvers": "approver" },
      },
    ]),
    CONNECTORS: JSON.stringify(
      connected.flatMap(([, tenant_id]) =>
        ["erp", "wms"].map((target) => ({
          tenant_id,
          target,
          base_url: "http://simulator:8100",
          token: simulator,
        })),
      ),
    ),
    WEBHOOK_SOURCES: JSON.stringify(
      Object.entries(COMPANIES).map(([name, tenant_id]) => ({
        name: `mail-${name.replace("_", "-")}`,
        tenant_id,
        secrets: [hook],
      })),
    ),
  };
  const person = (firstName, ...groups) => ({
    username: firstName.toLowerCase(),
    firstName,
    lastName: "Acme",
    email: `${firstName.toLowerCase()}@acme.example`,
    emailVerified: true,
    enabled: true,
    groups,
    credentials: [{ type: "password", value: password }],
  });
  const realm = {
    realm: "acme",
    enabled: true,
    groups: [{ name: "tracer-approvers" }],
    users: [person("Amir", "tracer-approvers"), person("Gus")],
    clients: [
      {
        clientId: "tracer",
        secret: client,
        redirectUris: [`http://127.0.0.1:${settings.PUBLISHED_PORT}/*`],
        attributes: { "pkce.code.challenge.method": "S256" },
        protocolMappers: [
          {
            name: "groups",
            protocol: "openid-connect",
            protocolMapper: "oidc-group-membership-mapper",
            config: { "claim.name": "groups", "full.path": "false", "id.token.claim": "true" },
          },
        ],
      },
    ],
  };
  writeFileSync(new URL(".realm.json", import.meta.url), JSON.stringify(realm));
  const file = new URL(".env", import.meta.url);
  writeFileSync(file, Object.entries(settings).map(([k, v]) => `${k}='${v}'\n`).join(""));
}
