# DevDeploy

**An internal developer platform that takes a GitHub repository to a running app on Kubernetes.** Connect a repo, choose your settings, and push. DevDeploy fetches that commit, builds the image, rolls it out, checks it's healthy, and keeps the last good version live if anything fails.

![Python](https://img.shields.io/badge/Python_3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js_16-000000?logo=nextdotjs&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-326CE5?logo=kubernetes&logoColor=white)
![Helm](https://img.shields.io/badge/Helm-0F1689?logo=helm&logoColor=white)
![Prometheus](https://img.shields.io/badge/Prometheus-E6522C?logo=prometheus&logoColor=white)
![Grafana](https://img.shields.io/badge/Grafana-F46800?logo=grafana&logoColor=white)

## How a deploy works

```mermaid
flowchart LR
  A[Git push] --> B[Signed webhook]
  M[Dashboard or CLI] --> C
  B --> C[Deploy job]
  C --> D[Docker build]
  D --> E[Image scan]
  E --> F[Kubernetes rollout]
  F --> G{Healthy?}
  G -->|Yes| H[New version live]
  G -->|No| I[Last good version stays live]
```

## Features

**Deploys**
- Manual deploys, or automatic ones when you push to the chosen branch
- Separate running apps for development, staging and production, so deploying one never replaces another
- Rollback to the previous release of the environment you choose, plus redeploy and cancel
- Preview environments for pull requests from the same repository (not forks)
- Per-app port, health check path, CPU, memory and replicas, set in the dashboard or in `devdeploy.yaml`
- Live build logs and deployment history
- Flutter projects built for the web without a Dockerfile ([guide](docs/flutter.md))

**Security and teams**
- Four roles, enforced by the API: owner, admin, developer and viewer
- Approvals before production deploys, on by default. Another admin or owner has to approve; if there is nobody else, you can approve your own and the audit log records it
- Signed GitHub webhooks, with repeated deliveries ignored
- Project secrets encrypted at rest, and an audit log
- Image scanning with Trivy, when it's installed

**Operations**
- Prometheus metrics from the API and the deploy worker, five alert rules and a Grafana dashboard
- A Helm chart for the API, worker and database migrations
- A GitLab CI pipeline definition that lints, tests, builds and offers a manual deploy
- A command-line tool for deploying from a terminal

## Quick start

You need Node.js 20+, Python 3.12+, [uv](https://github.com/astral-sh/uv) and Docker with Compose.

```bash
# Settings: the API reads apps/api/.env, the web app reads apps/web/.env.local
cp .env.example apps/api/.env
echo "NEXT_PUBLIC_API_URL=http://127.0.0.1:8741" > apps/web/.env.local

make install    # API, web and CLI dependencies
make up         # Postgres and Redis
make migrate    # database tables
```

No local Kubernetes cluster yet? Set `BUILD_MOCK_MODE=true` and `K8S_MOCK_MODE=true` in `apps/api/.env` to try the whole flow in demo mode.

Then start each of these in its own terminal:

```bash
make api        # http://127.0.0.1:8741, with API docs at /docs
```

```bash
make web        # http://127.0.0.1:43127
```

Open the web app, sign up, create a project, connect the mock GitHub App and press **Deploy**. Sign-in providers and GitHub run in mock mode by default, so you don't need any accounts.

### Choose how deploys run

| Mode | What you need | Settings in `apps/api/.env` |
|---|---|---|
| **Real builds on local Kubernetes** (default) | Docker, [kind](https://kind.sigs.k8s.io) and `kubectl`, set up with [this guide](docs/real-infra.md) | `BUILD_MOCK_MODE=false`<br>`K8S_MOCK_MODE=false` |
| **Demo, no cluster** | Nothing extra | `BUILD_MOCK_MODE=true`<br>`K8S_MOCK_MODE=true` |

## Command line

Create a key under **Settings → API keys**, then:

```bash
cd apps/cli
uv run devdeploy login --token dd_...
uv run devdeploy deploy <project-id> --environment development
```

## Tests and monitoring

```bash
make test         # API tests, which need Postgres and Redis running
make monitoring   # Prometheus on :9090, Grafana on :3001
```

The 63 API tests cover rollback, environment separation, approvals, failed builds, repo checkout, Flutter builds, webhooks, roles and metrics. Two of them need Docker and kind, and are skipped without them.

## Current limits

- **Local clusters only.** Real deploys run on kind. AWS is mocked, and the Terraform covers a starter VPC and ECR registry, not EKS.
- **The Helm chart runs the platform, not its builds.** Inside a cluster, builds and deploys use mock mode, and the web app isn't in the chart yet.
- **Approvals cover a branch, not a commit.** A manual deploy builds the newest commit at the time it is approved.
- **Per-project charts use sample data.** The platform's own Prometheus metrics are real.
- **Email isn't sent.** Notifications are logged, or posted to a webhook you choose.
- **Flutter means Flutter web.** DevDeploy hosts web apps; it doesn't build or publish Android and iOS apps.
- **Not built yet:** billing, managed databases, buildpacks, autoscaling, tracing, multi-cloud and high availability. The settings page lists them as placeholders.

## What's in the repo

| Folder | What it holds |
|---|---|
| [`apps/api`](apps/api) | FastAPI backend, deploy pipeline and worker |
| [`apps/web`](apps/web) | Next.js dashboard |
| [`apps/cli`](apps/cli) | Command-line tool |
| [`infrastructure`](infrastructure) | Helm chart, kind cluster config and Terraform |
| [`monitoring`](monitoring) | Prometheus, alert rules and Grafana dashboard |
| [`examples`](examples) | FastAPI and Flutter sample apps |
| [`docs`](docs) | Setup guides |

## Guides

- [Real Docker and Kubernetes setup](docs/real-infra.md)
- [Deploy a Flutter project](docs/flutter.md)
- [Connect a real GitHub App](docs/github-app.md)
- [Sign-in and OAuth providers](docs/auth.md)
- [Deploy automatically on push](docs/webhook-auto-deploy.md)
- [Share a public demo link](docs/shareable-demo.md)
- [Install with Helm](infrastructure/helm/README.md)

## License

[MIT](LICENSE)
