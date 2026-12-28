# CI

The pipeline is defined in [`.gitlab-ci.yml`](../.gitlab-ci.yml) at the root of the repo. It lints the API, web app, Helm chart and monitoring config, runs the API tests, builds the API image and offers a manual Helm deploy.
