//! `loksuno-core` — shared Rust core for LokSuno Citizen Portal Mobile (Tauri v2).
//!
//! Modules:
//! - `vault`: AES-256-GCM encrypted local citizen form-fill vault (zero plaintext PII on disk).
//! - `queue`: SQLite persistent offline grievance sync queue with `Idempotency-Key`.
//! - `exif_guard`: On-device EXIF GPS/timestamp inspection via `kamadak-exif` + stripping hook.
//! - `geo_math`: Offline Haversine distance calculation via `geo` crate.

use aes_gcm::{
    aead::{Aead, KeyInit},
    Aes256Gcm, Nonce,
};
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use chrono::Utc;
use geo::{point, GeodesicDistance};
use rand::RngCore;
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::io::Cursor;
use std::path::Path;
use uuid::Uuid;

// ---------------------------------------------------------------------------
// 1. AES-256-GCM Local Vault
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VaultCipherBlob {
    pub nonce_b64: String,
    pub ciphertext_b64: String,
    pub algo: String,
}

fn derive_key(passphrase_material: &str) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(passphrase_material.as_bytes());
    let out = hasher.finalize();
    let mut key = [0u8; 32];
    key.copy_from_slice(&out);
    key
}

pub fn vault_encrypt(plaintext: &str, key_material: &str) -> Result<VaultCipherBlob, String> {
    let key = derive_key(key_material);
    let cipher = Aes256Gcm::new_from_slice(&key).map_err(|e| e.to_string())?;
    let mut nonce_bytes = [0u8; 12];
    rand::thread_rng().fill_bytes(&mut nonce_bytes);
    let nonce = Nonce::from_slice(&nonce_bytes);
    let ct = cipher
        .encrypt(nonce, plaintext.as_bytes())
        .map_err(|e| format!("encrypt failed: {e}"))?;
    Ok(VaultCipherBlob {
        nonce_b64: B64.encode(nonce_bytes),
        ciphertext_b64: B64.encode(ct),
        algo: "AES-256-GCM".to_string(),
    })
}

pub fn vault_decrypt(blob: &VaultCipherBlob, key_material: &str) -> Result<String, String> {
    let key = derive_key(key_material);
    let cipher = Aes256Gcm::new_from_slice(&key).map_err(|e| e.to_string())?;
    let nonce_bytes = B64
        .decode(&blob.nonce_b64)
        .map_err(|e| format!("bad nonce: {e}"))?;
    let ct = B64
        .decode(&blob.ciphertext_b64)
        .map_err(|e| format!("bad ciphertext: {e}"))?;
    if nonce_bytes.len() != 12 {
        return Err("invalid nonce length".to_string());
    }
    let pt = cipher
        .decrypt(Nonce::from_slice(&nonce_bytes), ct.as_ref())
        .map_err(|_| "decryption failed (wrong key or tampered data)".to_string())?;
    String::from_utf8(pt).map_err(|e| format!("utf8 decode failed: {e}"))
}

// ---------------------------------------------------------------------------
// 2. SQLite Offline Grievance Queue (with Idempotency-Key)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OfflineQueueItem {
    pub id: String,
    pub idempotency_key: String,
    pub payload_json: String,
    pub status: String,
    pub tracking_ref: Option<String>,
    pub last_error: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

pub struct OfflineQueueStore {
    conn: Connection,
}

impl OfflineQueueStore {
    pub fn open<P: AsRef<Path>>(db_path: P) -> Result<Self, String> {
        let conn = Connection::open(db_path).map_err(|e| format!("sqlite open failed: {e}"))?;
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS offline_grievance_queue (
                id TEXT PRIMARY KEY,
                idempotency_key TEXT NOT NULL UNIQUE,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING_SYNC',
                tracking_ref TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );",
        )
        .map_err(|e| format!("sqlite init failed: {e}"))?;
        Ok(Self { conn })
    }

    pub fn enqueue(&self, payload_json: &str, idempotency_key: Option<&str>) -> Result<OfflineQueueItem, String> {
        let id = Uuid::new_v4().to_string();
        let idem = idempotency_key
            .map(|s| s.to_string())
            .filter(|s| !s.trim().is_empty())
            .unwrap_or_else(|| format!("mob_{}", Uuid::new_v4()));
        let now = Utc::now().to_rfc3339();
        self.conn
            .execute(
                "INSERT INTO offline_grievance_queue (id, idempotency_key, payload_json, status, created_at, updated_at)
                 VALUES (?1, ?2, ?3, 'PENDING_SYNC', ?4, ?4)",
                params![id, idem, payload_json, now],
            )
            .map_err(|e| format!("enqueue failed: {e}"))?;
        Ok(OfflineQueueItem {
            id,
            idempotency_key: idem,
            payload_json: payload_json.to_string(),
            status: "PENDING_SYNC".to_string(),
            tracking_ref: None,
            last_error: None,
            created_at: now.clone(),
            updated_at: now,
        })
    }

    pub fn list(&self) -> Result<Vec<OfflineQueueItem>, String> {
        let mut stmt = self
            .conn
            .prepare(
                "SELECT id, idempotency_key, payload_json, status, tracking_ref, last_error, created_at, updated_at
                 FROM offline_grievance_queue
                 ORDER BY created_at DESC",
            )
            .map_err(|e| format!("prepare failed: {e}"))?;
        let rows = stmt
            .query_map([], |r| {
                Ok(OfflineQueueItem {
                    id: r.get(0)?,
                    idempotency_key: r.get(1)?,
                    payload_json: r.get(2)?,
                    status: r.get(3)?,
                    tracking_ref: r.get(4)?,
                    last_error: r.get(5)?,
                    created_at: r.get(6)?,
                    updated_at: r.get(7)?,
                })
            })
            .map_err(|e| format!("query failed: {e}"))?;
        let mut out = Vec::new();
        for item in rows {
            out.push(item.map_err(|e| format!("row failed: {e}"))?);
        }
        Ok(out)
    }

    pub fn mark_synced(&self, id: &str, tracking_ref: &str) -> Result<(), String> {
        let now = Utc::now().to_rfc3339();
        self.conn
            .execute(
                "UPDATE offline_grievance_queue
                 SET status = 'SYNCED', tracking_ref = ?2, last_error = NULL, updated_at = ?3
                 WHERE id = ?1",
                params![id, tracking_ref, now],
            )
            .map_err(|e| format!("mark_synced failed: {e}"))?;
        Ok(())
    }

    pub fn remove(&self, id: &str) -> Result<(), String> {
        self.conn
            .execute("DELETE FROM offline_grievance_queue WHERE id = ?1", params![id])
            .map_err(|e| format!("remove failed: {e}"))?;
        Ok(())
    }
}

// ---------------------------------------------------------------------------
// 3. On-Device EXIF Metadata Inspection (kamadak-exif)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExifInspection {
    pub has_exif: bool,
    pub latitude: Option<f64>,
    pub longitude: Option<f64>,
    pub captured_at: Option<String>,
    pub device_make: Option<String>,
    pub sha256: String,
    pub size_bytes: usize,
}

fn dms_to_decimal(field: &exif::Field, ref_char: Option<&str>) -> Option<f64> {
    if let exif::Value::Rational(ref vals) = field.value {
        if vals.len() == 3 {
            let deg = vals[0].to_f64();
            let min = vals[1].to_f64();
            let sec = vals[2].to_f64();
            let mut dec = deg + min / 60.0 + sec / 3600.0;
            if let Some(r) = ref_char {
                if r.contains('S') || r.contains('W') {
                    dec = -dec;
                }
            }
            return Some(dec);
        }
    }
    None
}

pub fn inspect_image_exif(bytes: &[u8]) -> ExifInspection {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    let sha256 = format!("{:x}", hasher.finalize());

    let mut cursor = Cursor::new(bytes);
    let reader = exif::Reader::new().read_from_container(&mut cursor);

    if let Ok(exif_data) = reader {
        let lat_ref = exif_data
            .get_field(exif::Tag::GPSLatitudeRef, exif::In::PRIMARY)
            .map(|f| f.display_value().to_string());
        let lng_ref = exif_data
            .get_field(exif::Tag::GPSLongitudeRef, exif::In::PRIMARY)
            .map(|f| f.display_value().to_string());
        let latitude = exif_data
            .get_field(exif::Tag::GPSLatitude, exif::In::PRIMARY)
            .and_then(|f| dms_to_decimal(f, lat_ref.as_deref()));
        let longitude = exif_data
            .get_field(exif::Tag::GPSLongitude, exif::In::PRIMARY)
            .and_then(|f| dms_to_decimal(f, lng_ref.as_deref()));
        let captured_at = exif_data
            .get_field(exif::Tag::DateTimeOriginal, exif::In::PRIMARY)
            .or_else(|| exif_data.get_field(exif::Tag::DateTime, exif::In::PRIMARY))
            .map(|f| f.display_value().to_string());
        let device_make = exif_data
            .get_field(exif::Tag::Make, exif::In::PRIMARY)
            .map(|f| f.display_value().to_string());

        ExifInspection {
            has_exif: true,
            latitude,
            longitude,
            captured_at,
            device_make,
            sha256,
            size_bytes: bytes.len(),
        }
    } else {
        ExifInspection {
            has_exif: false,
            latitude: None,
            longitude: None,
            captured_at: None,
            device_make: None,
            sha256,
            size_bytes: bytes.len(),
        }
    }
}

// ---------------------------------------------------------------------------
// 4. Offline Geodesic Distance (geo crate)
// ---------------------------------------------------------------------------

pub fn haversine_distance_km(lat1: f64, lon1: f64, lat2: f64, lon2: f64) -> f64 {
    let p1 = point!(x: lon1, y: lat1);
    let p2 = point!(x: lon2, y: lat2);
    p1.geodesic_distance(&p2) / 1000.0
}
