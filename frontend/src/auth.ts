import {
  AuthenticationDetails,
  CognitoUser,
  CognitoUserPool,
  CognitoUserSession,
} from "amazon-cognito-identity-js";
import { config } from "./config";

export type Role = "desk" | "field" | "admin" | "none";
export type User = { sub: string; email: string; deskId: string; campId: string; role: Role; idToken: string };

const pool = config.mock
  ? null
  : new CognitoUserPool({ UserPoolId: config.userPoolId, ClientId: config.userPoolClientId });

function toUser(session: CognitoUserSession): User {
  const id = session.getIdToken();
  const p = id.decodePayload() as Record<string, unknown>;
  const groups = (p["cognito:groups"] as string[] | undefined) ?? [];
  const role = (["admin", "desk", "field"] as const).find((r) => groups.includes(r)) ?? "none";
  return {
    sub: String(p.sub),
    email: String(p.email ?? ""),
    deskId: String(p["custom:desk_id"] ?? "unassigned"),
    campId: String(p["custom:camp_id"] ?? "unassigned"),
    role,
    idToken: id.getJwtToken(),
  };
}

// ---------------------------------------------------------------- mock

const MOCK_KEY = "pm-mock-user";
export function mockSignIn(role: Role, deskId: string, name: string): User {
  const u: User = { sub: name, email: `${name}@demo`, deskId, campId: deskId === "desk-A" ? "1" : "2", role, idToken: "mock" };
  sessionStorage.setItem(MOCK_KEY, JSON.stringify(u));
  return u;
}

// ---------------------------------------------------------------- real

/** The current user with a fresh ID token (the SDK refreshes it if expired), or null. */
export function currentUser(): Promise<User | null> {
  if (config.mock) {
    const raw = sessionStorage.getItem(MOCK_KEY);
    return Promise.resolve(raw ? (JSON.parse(raw) as User) : null);
  }
  const cu = pool!.getCurrentUser();
  if (!cu) return Promise.resolve(null);
  return new Promise((resolve) =>
    cu.getSession((err: Error | null, s: CognitoUserSession | null) => resolve(err || !s ? null : toUser(s))),
  );
}

export type SignInResult = { user: User } | { newPasswordRequired: (pw: string) => Promise<User> };

export function signIn(email: string, password: string): Promise<SignInResult> {
  const cu = new CognitoUser({ Username: email.trim().toLowerCase(), Pool: pool! });
  const details = new AuthenticationDetails({ Username: email.trim().toLowerCase(), Password: password });
  return new Promise((resolve, reject) => {
    cu.authenticateUser(details, {
      onSuccess: (s) => resolve({ user: toUser(s) }),
      onFailure: (e) => reject(new Error(e?.message ?? "sign-in failed")),
      // First sign-in with the temporary password Cognito emailed.
      newPasswordRequired: () =>
        resolve({
          newPasswordRequired: (pw: string) =>
            new Promise<User>((res, rej) =>
              cu.completeNewPasswordChallenge(pw, {}, {
                onSuccess: (s) => res(toUser(s)),
                onFailure: (e) => rej(new Error(e?.message ?? "could not set password")),
              }),
            ),
        }),
    });
  });
}

export function signOut(): void {
  if (config.mock) sessionStorage.removeItem(MOCK_KEY);
  else pool!.getCurrentUser()?.signOut();
}
