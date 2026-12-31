use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use loksuno_core::{
    haversine_distance_km as core_distance_km, inspect_image_exif, vault_decrypt as core_decrypt,
    vault_encrypt as core_encrypt, ExifInspection, OfflineQueueItem, OfflineQueueStore,
    VaultCipherBlob,
};
use serde::Serialize;
use std::path::PathBuf;
use tauri::Manager;

#[derive(Serialize)]
struct AppHealthInfo {
    app: &'static str,
    portal_scope: &'static str,
    runtime: &'static str,
    version: &'static str,
}

fn queue_db_path(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    let dir = app
        .path()
        .app_data_dir()
        .map_err(|e| format!("failed to resolve app data dir: {e}"))?;
    std::fs::create_dir_all(&dir).map_err(|e| format!("failed to create app data dir: {e}"))?;
    Ok(dir.join("loksuno_offline_queue.sqlite"))
}

#[tauri::command]
fn app_health_info() -> AppHealthInfo {
    AppHealthInfo {
        app: "loksuno-mobile",
        portal_scope: "citizen_only",
        runtime: "tauri-v2-rust-core",
        version: env!("CARGO_PKG_VERSION"),
    }
}

#[tauri::command]
fn vault_encrypt(plaintext: String, key_material: String) -> Result<VaultCipherBlob, String> {
    core_encrypt(&plaintext, &key_material)
}

#[tauri::command]
fn vault_decrypt(blob: VaultCipherBlob, key_material: String) -> Result<String, String> {
    core_decrypt(&blob, &key_material)
}

#[tauri::command]
fn queue_enqueue(
    app: tauri::AppHandle,
    payload_json: String,
    idempotency_key: Option<String>,
) -> Result<OfflineQueueItem, String> {
    let store = OfflineQueueStore::open(queue_db_path(&app)?)?;
    store.enqueue(&payload_json, idempotency_key.as_deref())
}

#[tauri::command]
fn queue_list(app: tauri::AppHandle) -> Result<Vec<OfflineQueueItem>, String> {
    let store = OfflineQueueStore::open(queue_db_path(&app)?)?;
    store.list()
}

#[tauri::command]
fn queue_mark_synced(
    app: tauri::AppHandle,
    id: String,
    tracking_ref: String,
) -> Result<(), String> {
    let store = OfflineQueueStore::open(queue_db_path(&app)?)?;
    store.mark_synced(&id, &tracking_ref)
}

#[tauri::command]
fn queue_remove(app: tauri::AppHandle, id: String) -> Result<(), String> {
    let store = OfflineQueueStore::open(queue_db_path(&app)?)?;
    store.remove(&id)
}

#[tauri::command]
async fn inspect_evidence_exif(image_base64: String) -> Result<ExifInspection, String> {
    tokio::task::spawn_blocking(move || {
        let raw = B64
            .decode(image_base64)
            .map_err(|e| format!("invalid base64 image: {e}"))?;
        Ok(inspect_image_exif(&raw))
    })
    .await
    .map_err(|e| format!("exif task failed: {e}"))?
}

#[tauri::command]
fn haversine_distance_km(lat1: f64, lon1: f64, lat2: f64, lon2: f64) -> f64 {
    core_distance_km(lat1, lon1, lat2, lon2)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            app_health_info,
            vault_encrypt,
            vault_decrypt,
            queue_enqueue,
            queue_list,
            queue_mark_synced,
            queue_remove,
            inspect_evidence_exif,
            haversine_distance_km
        ])
        .run(tauri::generate_context!())
        .expect("error while running LokSuno Citizen Mobile");
}
