# Helm chart

Installs the DevDeploy API, worker and database migrations, plus optional Postgres and Redis.

```bash
docker build -t devdeploy-api:0.1.0 apps/api
kind load docker-image devdeploy-api:0.1.0 --name devdeploy
helm install devdeploy infrastructure/helm/devdeploy -f infrastructure/helm/devdeploy/values-dev.yaml --wait
kubectl port-forward svc/devdeploy-api 8741:80
```

`values-dev.yaml` holds throwaway secrets for local clusters. Without it the chart refuses to install until you set your own. For production, use managed databases and `secrets.existingSecret`.

**Limits**

- Builds and deploys run in mock mode inside the cluster, because the pipeline needs a Docker daemon and the kind CLI, which a pod doesn't have.
- The web app is not in the chart.
- The worker restarts once or twice on first install, until Redis is ready.

`.gitlab-ci.yml` lints the chart on every pipeline. It offers a manual deploy job once `KUBECONFIG` and `HELM_VALUES` are set as File variables.
