fn main() {
    if let Ok(target) = std::env::var("TARGET") {
        println!("cargo:rustc-env=OFFLINE_LLM_TARGET_TRIPLE={target}");
    }
    tauri_build::build()
}
