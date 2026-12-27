use std::path::PathBuf;

fn token_path() -> PathBuf {
    let root = std::env::var_os("LENA_DATA_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            // A prebuilt shell may have moved since compilation.
            std::env::current_exe()
                .ok()
                .and_then(|exe| exe.ancestors().nth(5).map(PathBuf::from))
                .unwrap_or_else(|| PathBuf::from("."))
                .join("data")
        });
    root.join("bridge_token")
}

#[tauri::command]
fn read_bridge_token() -> Option<String> {
    let value = std::fs::read_to_string(token_path()).ok()?;
    let token = value.trim();
    if token.len() == 32
        && token
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_')
    {
        Some(token.to_owned())
    } else {
        None
    }
}

mod owner;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![read_bridge_token, owner::owner_request])
        .plugin(tauri_plugin_shell::init())
        .run(tauri::generate_context!())
        .expect("error while running F.R.I.D.A.Y.");
}
