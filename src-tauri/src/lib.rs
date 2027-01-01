use std::env;
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{Manager, RunEvent};

const BACKEND_BIN_BASE: &str = "offline-llm-backend";

#[derive(Clone, Serialize)]
struct BackendInfo {
    api_url: String,
    data_dir: String,
    logs_path: String,
    app_version: String,
}

struct BackendState {
    child: Mutex<Option<Child>>,
    info: BackendInfo,
    port: u16,
}

impl BackendState {
    /// Ask the backend to stop gracefully (so it terminates llama-server
    /// children inside its ASGI lifespan), then kill it if it does not exit.
    fn shutdown(&self) {
        let mut guard = match self.child.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        };
        let Some(mut child) = guard.take() else {
            return;
        };
        request_backend_shutdown(self.port);
        let deadline = Instant::now() + Duration::from_secs(6);
        loop {
            match child.try_wait() {
                Ok(Some(_)) => return,
                Ok(None) if Instant::now() < deadline => {
                    std::thread::sleep(Duration::from_millis(60));
                }
                _ => break,
            }
        }
        let _ = child.kill();
        let _ = child.wait();
    }
}

impl Drop for BackendState {
    fn drop(&mut self) {
        self.shutdown();
    }
}

fn data_dir() -> Result<PathBuf, String> {
    if let Ok(override_dir) = env::var("OFFLINE_LLM_DATA_DIR") {
        let trimmed = override_dir.trim();
        if !trimmed.is_empty() {
            return Ok(PathBuf::from(trimmed));
        }
    }
    if cfg!(target_os = "macos") {
        let home = env::var("HOME").map_err(|_| "HOME is not set".to_string())?;
        return Ok(PathBuf::from(home)
            .join("Library")
            .join("Application Support")
            .join("OfflineLLM"));
    }
    if cfg!(target_os = "windows") {
        let base = env::var("LOCALAPPDATA")
            .or_else(|_| env::var("APPDATA"))
            .map_err(|_| "LOCALAPPDATA is not set".to_string())?;
        return Ok(PathBuf::from(base).join("OfflineLLM"));
    }
    if let Ok(xdg) = env::var("XDG_DATA_HOME") {
        if !xdg.trim().is_empty() {
            return Ok(PathBuf::from(xdg).join("offline-llm"));
        }
    }
    let home = env::var("HOME").map_err(|_| "HOME is not set".to_string())?;
    Ok(PathBuf::from(home)
        .join(".local")
        .join("share")
        .join("offline-llm"))
}

fn binary_candidates() -> Vec<PathBuf> {
    let name = if cfg!(windows) {
        format!("{BACKEND_BIN_BASE}.exe")
    } else {
        BACKEND_BIN_BASE.to_string()
    };
    let triple_name = if cfg!(windows) {
        format!("{BACKEND_BIN_BASE}-{}.exe", env!("OFFLINE_LLM_TARGET_TRIPLE"))
    } else {
        format!("{BACKEND_BIN_BASE}-{}", env!("OFFLINE_LLM_TARGET_TRIPLE"))
    };
    let mut candidates = Vec::new();
    if let Ok(exe) = env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join(&name));
            candidates.push(dir.join(&triple_name));
            if let Some(parent) = dir.parent() {
                candidates.push(parent.join("Resources").join(&name));
                candidates.push(parent.join("Resources").join(&triple_name));
                candidates.push(parent.join("MacOS").join(&name));
            }
        }
    }
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    candidates.push(manifest_dir.join("binaries").join(&triple_name));
    candidates.push(manifest_dir.join("binaries").join(&name));
    candidates
}

fn locate_backend_binary() -> Result<PathBuf, String> {
    let candidates = binary_candidates();
    for candidate in &candidates {
        if candidate.is_file() {
            return Ok(candidate.clone());
        }
    }
    Err(format!(
        "The bundled backend executable was not found. Checked: {}",
        candidates
            .iter()
            .map(|path| path.display().to_string())
            .collect::<Vec<_>>()
            .join(", ")
    ))
}

fn free_loopback_port() -> Result<u16, String> {
    let listener = TcpListener::bind(("127.0.0.1", 0))
        .map_err(|error| format!("Could not reserve a loopback port: {error}"))?;
    let port = listener
        .local_addr()
        .map_err(|error| format!("Could not read the reserved loopback port: {error}"))?
        .port();
    drop(listener);
    Ok(port)
}

fn start_backend() -> Result<BackendState, Box<dyn std::error::Error>> {
    let data_dir = data_dir().map_err(|message| std::io::Error::other(message))?;
    let logs_path = data_dir.join("logs");
    fs::create_dir_all(&logs_path)?;
    let log_file = logs_path.join("backend.log");
    let binary = locate_backend_binary().map_err(|message| std::io::Error::other(message))?;
    let port = free_loopback_port().map_err(|message| std::io::Error::other(message))?;

    let stdout = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_file)?;
    let stderr = stdout.try_clone()?;

    let mut command = Command::new(&binary);
    command
        .current_dir(&data_dir)
        .env("OFFLINE_LLM_DESKTOP", "1")
        .env("OFFLINE_LLM_DATA_DIR", &data_dir)
        .env("OFFLINE_LLM_API_PORT", port.to_string())
        .env("OFFLINE_LLM_PARENT_PID", std::process::id().to_string())
        .env("OFFLINE_LLM_LOG_LEVEL", "INFO")
        .stdin(Stdio::null())
        .stdout(Stdio::from(stdout))
        .stderr(Stdio::from(stderr));

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        // CREATE_NO_WINDOW: the console PyInstaller build runs headlessly.
        command.creation_flags(0x0800_0000);
    }

    let child = command.spawn().map_err(|error| {
        std::io::Error::other(format!(
            "Could not start the backend sidecar at {}: {error}",
            binary.display()
        ))
    })?;

    let info = BackendInfo {
        api_url: format!("http://127.0.0.1:{port}"),
        data_dir: data_dir.display().to_string(),
        logs_path: log_file.display().to_string(),
        app_version: env!("CARGO_PKG_VERSION").to_string(),
    };

    Ok(BackendState {
        child: Mutex::new(Some(child)),
        info,
        port,
    })
}

fn request_backend_shutdown(port: u16) {
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_millis(700)) else {
        return;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(900)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(900)));
    let request = format!(
        "POST /api/desktop/shutdown HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    );
    let _ = stream.write_all(request.as_bytes());
    let mut buffer = [0_u8; 512];
    let _ = stream.read(&mut buffer);
}

#[tauri::command]
fn get_backend_info(state: tauri::State<'_, BackendState>) -> BackendInfo {
    state.info.clone()
}

#[derive(Serialize)]
struct UpdateConfig {
    enabled: bool,
    reason: Option<String>,
}

#[tauri::command]
fn get_update_config(app: tauri::AppHandle) -> UpdateConfig {
    let updater = app.config().plugins.0.get("updater");
    let pubkey = updater
        .and_then(|value| value.get("pubkey"))
        .and_then(|value| value.as_str())
        .unwrap_or("")
        .trim();
    let endpoints = updater
        .and_then(|value| value.get("endpoints"))
        .and_then(|value| value.as_array())
        .map(|items| {
            items
                .iter()
                .filter_map(|item| item.as_str())
                .filter(|url| !url.trim().is_empty())
                .count()
        })
        .unwrap_or(0);
    if pubkey.is_empty() || endpoints == 0 {
        return UpdateConfig {
            enabled: false,
            reason: Some(
                "This build does not include a signed update feed. Install new releases manually."
                    .to_string(),
            ),
        };
    }
    UpdateConfig {
        enabled: true,
        reason: None,
    }
}

pub fn run() {
    let builder = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(|app| {
            let state = start_backend()?;
            app.manage(state);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![get_backend_info, get_update_config]);

    let app = builder
        .build(tauri::generate_context!())
        .expect("error while building the Offline LLM desktop application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<BackendState>() {
                state.shutdown();
            }
        }
    });
}
