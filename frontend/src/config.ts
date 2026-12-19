const env = import.meta.env;

export const config = {
  apiUrl: (env.VITE_API_URL as string) ?? "",
  wsUrl: (env.VITE_WS_URL as string) ?? "",
  region: (env.VITE_REGION as string) ?? "ap-south-1",
  userPoolId: (env.VITE_USER_POOL_ID as string) ?? "",
  userPoolClientId: (env.VITE_USER_POOL_CLIENT_ID as string) ?? "",
  identityPoolId: (env.VITE_IDENTITY_POOL_ID as string) ?? "",
  transcribeVocabulary: (env.VITE_TRANSCRIBE_VOCABULARY as string) ?? "",
  // Real basemap for the staff map (Amazon Location, Maps API v2). Empty = drawn map only.
  mapApiKey: (env.VITE_MAP_API_KEY as string) ?? "",
  mapStyle: (env.VITE_MAP_STYLE as string) || "Standard",
  // VITE_MOCK=1: no AWS at all. Sign in as any role, data lives in memory (see mock.ts).
  mock: env.VITE_MOCK === "1",
};
