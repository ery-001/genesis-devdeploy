# Monitoring

The API and the deployment worker export real Prometheus metrics about the control plane.

```bash
make api          # serves /metrics on :8741
make worker       # serves /metrics on :9101
make monitoring   # Prometheus on :9090, Grafana on :3001 (admin / devdeploy)
```

| Metric | Meaning |
|---|---|
| `devdeploy_http_requests_total` | API requests by method, route and status |
| `devdeploy_http_request_duration_seconds` | API latency histogram |
| `devdeploy_deployments_total` | Finished deployments by result |
| `devdeploy_deployment_duration_seconds` | Build start to success or failure |
| `devdeploy_deployment_jobs`, `devdeploy_queue_depth`, `devdeploy_current_releases` | State read from Postgres and Redis on each scrape |
| `devdeploy_dependency_up` | Whether Postgres and Redis answered |

- `alerts.yml` has five alert rules. Alertmanager is not set up, so alerts show in Prometheus but notify nobody.
- `/metrics` has no authentication. It carries no project, user or organization names, but keep it off the public internet. The Helm ingress routes only `/api`.
- Set `METRICS_ENABLED=false` to turn metrics off.

**Not covered:** metrics for the apps DevDeploy deploys. `GET /api/v1/projects/{id}/metrics`, which feeds the dashboard in the web app, still returns synthetic CPU, memory and request numbers.
