import { GOOGLE_API_KEY, GOOGLE_APP_ID } from "./config";

const PICKER_SRC = "https://apis.google.com/js/api.js";
const FOLDER = "application/vnd.google-apps.folder";

export const pickerAvailable = () => Boolean(GOOGLE_API_KEY && GOOGLE_APP_ID);

let loading;
// Load Google's file picker once
const loadPicker = () => {
  loading ??= new Promise((resolve, reject) => {
    const failed = () => reject(new Error("Could not load Google's file picker. Check that nothing is blocking apis.google.com, and try again."));
    const ready = () => window.gapi.load("picker", { callback: () => resolve(window.google.picker), onerror: failed });
    if (window.gapi) {
      ready();
      return;
    }
    const script = document.createElement("script");
    script.src = PICKER_SRC;
    script.async = true;
    script.onload = ready;
    script.onerror = failed;
    document.head.appendChild(script);
  }).catch((e) => {
    loading = undefined;
    throw e;
  });
  return loading;
};

// Let the user choose PDFs (and folders) from their Drive; choosing is what lets the app open them.
// Returns the ids of what they chose: none if they closed the picker.
export async function pickFromDrive(accessToken) {
  const picker = await loadPicker();
  return new Promise((resolve) => {
    const files = new picker.DocsView(picker.ViewId.DOCS)
      .setParent("root")
      .setIncludeFolders(true)
      .setSelectFolderEnabled(true)
      .setMimeTypes(`application/pdf,${FOLDER}`)
      .setMode(picker.DocsViewMode.LIST); // the app may not see thumbnails
    const dialog = new picker.PickerBuilder()
      .setTitle("Open the score's folder, then select all of its files")
      .addView(files)
      .enableFeature(picker.Feature.MULTISELECT_ENABLED)
      .setOAuthToken(accessToken)
      .setDeveloperKey(GOOGLE_API_KEY)
      .setAppId(GOOGLE_APP_ID)
      .setCallback((data) => {
        const action = data[picker.Response.ACTION];
        if (action !== picker.Action.PICKED && action !== picker.Action.CANCEL) return; // eg. "loaded"
        dialog.dispose();
        resolve((data[picker.Response.DOCUMENTS] ?? []).map((d) => d[picker.Document.ID]));
      })
      .build();
    dialog.setVisible(true);
  });
}
