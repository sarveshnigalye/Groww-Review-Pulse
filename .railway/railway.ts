// Railway setup for the weekly Groww review pulse. See README.md, "Deploy to Railway".
//
//   npm ci
//   railway link
//   railway config plan     # read the changes first
//   railway config apply
//
// Set the secrets once with `railway variable set`; they are never written in this file.

import { defineRailway, github, preserve, project, service, volume } from "railway/iac";

const REPO = "sarveshnigalye/Groww-Review-Pulse";

export default defineRailway(() => {
  // Reviews, themes per review, the run ledger, notes and logs.
  const data = volume("pulse-data", { sizeMB: 1024 });

  // A scheduled job, not a website: it has no public address and no open port.
  const pulse = service("pulse", {
    source: github(REPO, { branch: "master" }),
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile" },
    deploy: {
      cronSchedule: "30 3 * * 1", // UTC, so Mondays at 09:00 in India
      restartPolicyType: "NEVER", // a failed delivery must be checked, not repeated
    },
    volumeMounts: { "/srv/pulse/data": data },
    env: {
      GROQ_API_KEY: preserve(),
      PULSE_DOC_ID: preserve(),
      PULSE_EMAIL_TO: preserve(),
      // Login for the MCP server inside the container.
      GOOGLE_CLIENT_ID: preserve(),
      GOOGLE_CLIENT_SECRET: preserve(),
      GOOGLE_REDIRECT_URI: "http://localhost:3000/oauth/callback",
      GOOGLE_TOKENS_JSON: preserve(),
    },
  });

  return project("groww-review-pulse", { resources: [pulse, data] });
});
