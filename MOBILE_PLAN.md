# Vaani mobile plan: web, Android and iPhone

Date: 29 November 2026. Prototype phase ends 6 December; demo day is 18–19 December.

## Where Vaani is today

Vaani is one web page (`web/`) and one Python server (`app/`), usable in a modern browser on all
three platforms. It has no store-style Android or iPhone app.

- Install to home screen is built but **not committed or published**.
- Nothing from this round of changes has been tried on a real phone.

## Options

| Option | What changes | What you get | Estimated effort |
|---|---|---|---|
| **A. Installable web app** | Publish, then test on phones | Home-screen icon on Android and iPhone, no app store | Under a day |
| **B. Capacitor wrapper** | Keep `web/`, add `android/` and `ios/` shells | APK and iPhone app from the same code | 2–4 days |
| **C. Flutter rewrite** | Replace `web/` with Dart; server stays | One Dart codebase for all three | 1–2 weeks |

Effort figures are rough estimates, not measured.

## Recommendation

1. Use **A** until the prototype phase ends on 6 December.
2. If real apps are needed afterwards, choose **B**.
3. Choose **C** only if Vaani and Agro Nova should share one technology.

## A. Installable web app

- [ ] Redeploy **both** Cloud Run and the hosting site (`python -m scripts.deploy_hosting`).
      Hosting alone leaves the Tickets button failing.
- [ ] Test on a real Android phone and a real iPhone:
  - [ ] Install to the home screen (on iPhone: Share, then "Add to Home Screen").
  - [ ] Sound plays on iPhone. `web/app.js` creates the audio context only after the mic
        permission step, which can leave audio muted there.
  - [ ] Vaani does not hear itself through the speaker.
  - [ ] The screen stays on during a session.
  - [ ] Behaviour when the app goes to the background (expect the mic to stop).
  - [ ] Interrupting Vaani mid-reply works.

## B. Capacitor wrapper

Everything in A's testing, plus:

- [ ] Make the server address configurable. The relative `/api` addresses and the `.web.app`
      check in `web/app.js` would otherwise point at the phone itself.
- [ ] Allow requests from the app in `app/main.py` (CORS).
- [ ] Declare microphone permission in the Android manifest and the iPhone `Info.plist`.
- [ ] Hide the Install button inside the app.
- [ ] Check that mic capture and screen wake lock work inside the wrapper on both phones.

## C. Flutter rewrite

- [ ] **Prototype live audio first.** This is the main risk: streaming the mic, playing replies
      and stopping the moment the user interrupts. Agro Nova has nothing like it to copy.
- [ ] Rebuild the screens and translations.
- [ ] Keep the server, tools and confirm-before-save rule. Allow the web version to connect (CORS).
- [ ] Add camera, location or other permission text and platform keys for each platform used.
      Agro Nova's iPhone project is missing several of these.
- [ ] Build web, Android and iPhone in the automated checks, not only analysis and tests.

## Needed for B or C

- A Mac with Xcode for iPhone builds.
- A paid Apple developer account for TestFlight or the App Store.
- A Google Play developer account (one-time fee) for Play Store release.
- App signing set up for release builds.

## Open decisions

- Are store apps needed at all, or is an installable web app enough?
- If yes, is distribution by direct APK and TestFlight enough, or public store listings?
