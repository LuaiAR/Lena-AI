use serde_json::Value;
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdout, Command, Stdio};
use std::sync::Mutex;

struct Session {
    child: Child,
    reader: BufReader<ChildStdout>,
}

impl Session {
    fn start() -> Result<Self, String> {
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let backend = exe
            .ancestors()
            .nth(5)
            .ok_or("Cannot locate Lena.")?
            .join("backend");
        let mut cmd = Command::new(backend.join(".venv/Scripts/python.exe"));
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000);
        }
        let mut child = cmd
            .current_dir(backend)
            .args(["-B", "-s", "-X", "utf8", "-m", "core.owner_api"])
            .env_remove("PYTHONPATH")
            .env_remove("PYTHONHOME")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|_| "Cannot start local owner service. Check the Python environment.")?;
        let reader = BufReader::new(child.stdout.take().ok_or("Cannot read service output.")?);
        Ok(Self { child, reader })
    }

    fn request(&mut self, request: &Value) -> std::io::Result<Value> {
        let input = self
            .child
            .stdin
            .as_mut()
            .ok_or(std::io::ErrorKind::BrokenPipe)?;
        writeln!(input, "{}", request)?;
        input.flush()?;
        let mut line = String::new();
        self.reader.read_line(&mut line)?;
        Ok(serde_json::from_str(&line)?)
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

static OWNER: Mutex<Option<Session>> = Mutex::new(None);

#[tauri::command]
pub async fn owner_request(
    window: tauri::WebviewWindow,
    page: String,
    body: Value,
) -> Result<Value, String> {
    if window.label() != "brain" || !matches!(page.as_str(), "phone" | "owner" | "assistant") {
        return Err("Open this workspace in Neural Core.".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let service = &OWNER;
        let mut slot = service.lock().map_err(|_| "Local service unavailable.")?;
        if slot.is_none() {
            *slot = Some(Session::start()?);
        }
        let req = serde_json::json!({"page":page, "body":body});
        match slot.as_mut().unwrap().request(&req) {
            Ok(mut res) => match res.get("error").and_then(Value::as_str) {
                Some(error) => Err(error.to_owned()),
                None => Ok(res["ok"].take()),
            },
            Err(_) => {
                *slot = None;
                Err("Connection interrupted. Refresh to check the result before retrying.".into())
            }
        }
    })
    .await
    .map_err(|_| "Local request interrupted.")?
}
