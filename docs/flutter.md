# Deploy a Flutter project

DevDeploy builds the **web** version of a Flutter app and serves it with nginx. It doesn't build Android or iOS apps.

1. Attach the GitHub repo to a project. `pubspec.yaml` must be at the top of the repo.
2. Leave **Dockerfile path** as `Dockerfile`. If the repo has one, DevDeploy uses it. If not, it uses the built-in Flutter build.
3. Press **Deploy**. The port and health path in Runtime settings work as they are.

The first build downloads the Flutter SDK, so it takes several minutes. Later builds reuse it.

## Flutter version

Pin an exact version in `.fvmrc` (`{"flutter": "3.24.0"}`) or as `environment: flutter: 3.24.0` in `pubspec.yaml`. Otherwise DevDeploy uses the stable channel as it was when the SDK was first downloaded; pin a version to control upgrades.

## Settings your app reads

Flutter web apps are compiled ahead of time, so ordinary variables don't reach them. Add a project variable that starts with `DART_DEFINE_` and leave **secret** off:

`DART_DEFINE_API_URL` = `https://api.example.com`

```dart
const apiUrl = String.fromEnvironment('API_URL');
```

These values can be read by anyone who opens the app. Variables marked secret are never included. Redeploy after changing one.

## Try it

Connect the mock GitHub App and attach `mock-org/sample-flutter-app`. With `BUILD_MOCK_MODE=false`, this builds [`examples/sample-flutter-app`](../examples/sample-flutter-app).

## Limits

- Apps in a subfolder of a repo need their own Dockerfile.
- Packages from private repositories or registries need their own Dockerfile.
