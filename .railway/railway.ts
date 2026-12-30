import { defineRailway, github, postgres, project, service } from "railway/iac";

/**
 * The private Veytrix deployment. Only `web` gets a public URL, and that URL is
 * created by hand in Railway. Secrets are typed into Railway and listed under
 * `ignore`, so this file never reads, holds, or overwrites one.
 *
 * `api` updates the database tables before each new version starts, so a merged
 * migration reaches the hosted database without another prompt. The owner
 * approved that on 23 December 2026. See docs/hosting.md.
 *
 * Preview with `railway config plan`. `apply` starts billing, so the owner approves it first.
 */
const source = github("DekuWorks/veytrix", { branch: "main" });
const MEGABYTE = 1024 * 1024;

const SECRETS = [
  "api/VEYTRIX_OWNER_PASSWORD_HASH",
  "api/VEYTRIX_OWNER_TOTP_SECRET",
  "api/ANTHROPIC_API_KEY",
  "worker/ANTHROPIC_API_KEY",
  "worker/ALPACA_PAPER_API_KEY",
  "worker/ALPACA_PAPER_SECRET_KEY",
  "worker/VEYTRIX_SEC_CONTACT",
];

function limits(memoryMegabytes: number, cpu: number) {
  return { containers: { cpu, memoryBytes: memoryMegabytes * MEGABYTE } };
}

export default defineRailway(() => {
  const db = postgres("postgres", {
    volume: { backupSchedules: ["DAILY", "WEEKLY"] },
  });

  const posture = {
    VEYTRIX_ENV: "hosted",
    VEYTRIX_MODE: "paper",
    VEYTRIX_ENABLE_LIVE_BROKER: "0",
    VEYTRIX_PAPER_DESKS_ENABLED: "1",
    DATABASE_URL: db.env.DATABASE_URL,
  };
  const pythonBuild = {
    builder: "DOCKERFILE" as const,
    dockerfilePath: "infra/docker/api.Dockerfile",
    watchPatterns: [
      "services/**",
      "config/**",
      "infra/docker/api*",
      "pyproject.toml",
    ],
  };

  const api = service("api", {
    source,
    build: pythonBuild,
    // Brings the tables up to date before a new version starts. If it fails or
    // runs past the timeout, Railway keeps the old version. The worker waits.
    preDeploy: "alembic -c /app/services/api/alembic.ini upgrade head",
    healthcheck: "/api/v1/health",
    healthcheckTimeout: 120,
    deploy: {
      preDeployTimeoutSeconds: 300,
      restartPolicyType: "ON_FAILURE",
      restartPolicyMaxRetries: 10,
      limitOverride: limits(512, 1),
    },
    env: {
      ...posture,
      PORT: "8000",
      VEYTRIX_PUBLIC_ORIGIN: "https://${{web.RAILWAY_PUBLIC_DOMAIN}}",
      VEYTRIX_TRUSTED_PROXY: "${{web.RAILWAY_PRIVATE_DOMAIN}}",
    },
  });

  const worker = service("worker", {
    source,
    build: pythonBuild,
    start: "python -m veytrix_api.worker",
    deploy: {
      restartPolicyType: "ALWAYS",
      limitOverride: limits(512, 1),
    },
    env: posture,
  });

  const web = service("web", {
    source,
    build: {
      builder: "DOCKERFILE",
      dockerfilePath: "infra/docker/web.Dockerfile",
      watchPatterns: [
        "apps/web/**",
        "infra/docker/web.Dockerfile",
        "infra/docker/nginx.conf.template",
      ],
    },
    healthcheck: "/healthz",
    healthcheckTimeout: 60,
    deploy: {
      restartPolicyType: "ON_FAILURE",
      restartPolicyMaxRetries: 10,
      limitOverride: limits(256, 0.5),
    },
    env: {
      PORT: "8080",
      API_UPSTREAM: "${{api.RAILWAY_PRIVATE_DOMAIN}}:8000",
    },
  });

  return project("veytrix", {
    variables: { ignore: SECRETS },
    resources: [db, api, worker, web],
  });
});
