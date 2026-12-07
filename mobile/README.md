# HUNTING BUDDY mobile

HUNTING BUDDY is an Expo / React Native app for Android and iOS. It connects to the repository's FastAPI service for weather, sunrise and moon times, saved map spots, and the Buddy assistant. The checklist is stored on the device and works offline.

## Run locally

```sh
cd mobile
npm install
npm start
```

Install Expo Go on a device and scan the QR code, or run `npm run android` / `npm run ios` with the corresponding simulator or native toolchain installed.

## Connect the API

Open Settings in the app and enter the base URL of the running FastAPI server and a 5-digit US ZIP code. For example:

- Android emulator: `http://10.0.2.2:8000`
- iOS simulator: `http://127.0.0.1:8000`
- Physical device: use the computer's LAN IP address, such as `http://192.168.1.20:8000`
- Hosted server: use its HTTPS URL

The API host must be reachable from the device. Configure weather provider credentials and the Gemini key on the server; do not put provider secrets in the mobile app.

To supply a default API URL at build time, set `EXPO_PUBLIC_API_URL`. Users can still change it from Settings.

## Build Android and iOS apps

Install the EAS CLI, sign in, and configure the app's Android / Apple signing credentials:

```sh
npm install --global eas-cli
eas build --platform android --profile production
eas build --platform ios --profile production
```

EAS Build produces the installable Android and iOS binaries. Apple Developer credentials are required for iOS distribution. `npm run check` exports both platform bundles to verify the app builds.
