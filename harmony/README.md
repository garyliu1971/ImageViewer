# ImageViewer – HarmonyOS shell (Mate 70 / HarmonyOS 5+)

Thin ArkTS app: one `Web` component loading the deployed PWA
`https://gary-pyreader.eastasia.cloudapp.azure.com/iv/`. All viewer logic stays in the web app,
so updating `/iv/` on the server updates the phone app with no rebuild.

Only the source files are kept here (hand-written DevEco project boilerplate is fragile).
You generate the project skeleton in DevEco Studio, then overlay these files.

## Build & install (own device, debug signature)

1. Install DevEco Studio (latest), sign in with your Huawei ID.
2. File > New > Create Project > **Empty Ability** (Stage model, ArkTS), bundle name e.g.
   `com.garyliu.imageviewer`, device type Phone. Save it anywhere (or into this folder).
3. Overlay from this repo into the generated project:
   - `entry/src/main/ets/pages/Index.ets` (replace)
   - `entry/src/main/ets/entryability/EntryAbility.ets` (replace)
   - `entry/src/main/module.json5`: add INTERNET permission + `auto_rotation`
     (see `module.json5.snippet`).
   - App icon: replace `AppScope/resources/base/media/app_icon.png` and
     `entry/src/main/resources/base/media/icon.png` with `../icons/icon-512.png`.
   - App name: set `app_name` / `EntryAbility_label` in the string.json files to `ImageViewer`.
4. Phone: Settings > About phone > tap build number 7x > developer mode; enable
   Developer options > USB debugging; plug in USB, accept the prompt.
5. DevEco: File > Project Structure > Signing Configs > check
   **Automatically generate signature** (needs the phone connected + Huawei ID login).
6. Run (green triangle) on the phone, or build a signed HAP and
   `hdc install entry-default-signed.hap`.

## Notes
- Debug-signed packages expire (profile validity is limited); re-run to refresh. Long-term
  distribution needs AppGallery Connect (internal test / release).
- Local files (cbz/epub/pdf/rar) use the page's `<input type=file>` -> system file picker.
- Back key: navigates web history, then double-back to exit.
- `setWebDebuggingAccess(true)` is on; use `hdc fport` + chrome://inspect to debug the page.
- Unverified on a real device: Range reads, file picker, video playback inside ArkWeb.
