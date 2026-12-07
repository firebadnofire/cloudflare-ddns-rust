// cf-ddns.rs — Update a Cloudflare DNS record (A or AAAA) to current public IP
// Usage: cf-ddns [-4|-6] ddns.example.com
// Logs to both terminal and ./.ddns.log
//
// Env file expected at ./.auth.env with at least one of:
//   CF_API_TOKEN=...                         # Preferred (scoped token)
// or
//   CF_EMAIL=you@example.com
//   CF_API_KEY=global_api_key                # Legacy global key
//
// Optional in ./.auth.env:
//   CF_ZONE=example.com                      # If omitted, inferred by stripping first label of record
//   CF_TTL=120                               # TTL seconds (default 120)
//   CF_PROXIED=false                         # true/false (default false)
//   CF_API_BASE=https://api.cloudflare.com/client/v4
//   IPV4_ENDPOINT=https://ipv4.icanhazip.com
//   IPV6_ENDPOINT=https://ipv6.icanhazip.com
//
// Build (Cargo.toml):
//   [dependencies]
//   reqwest = { version = "0.12", features = ["blocking", "json"] }
//   serde_json = "1"
//   dotenvy = "0.15"
//
// Notes:
// • If you want to keep using your own IP echo host (e.g., ip.archuser.org),
//   set IPV4_ENDPOINT and IPV6_ENDPOINT accordingly. For family-safe behavior,
//   ensure those hostnames only publish A or AAAA respectively.

use std::env;
use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::net::{IpAddr};
use std::path::Path;
use std::process::exit;
use std::time::Duration;

use reqwest::blocking::Client;
use reqwest::header::{HeaderMap, HeaderValue, AUTHORIZATION, CONTENT_TYPE};
use serde_json::Value;

#[derive(Copy, Clone, Debug)]
enum Family { V4, V6 }

struct Logger {
    file: File,
}

impl Logger {
    fn new(path: &str) -> io::Result<Self> {
        let file = OpenOptions::new().create(true).append(true).open(path)?;
        Ok(Self { file })
    }

    fn log<S: AsRef<str>>(&mut self, msg: S) {
        let ts = chrono_like_now();
        let line = format!("[{}] {}\n", ts, msg.as_ref());
        // write to stdout
        let _ = print!("{}", line);
        let _ = io::stdout().flush();
        // append to file
        let _ = self.file.write_all(line.as_bytes());
        let _ = self.file.flush();
    }
}

fn main() {
    // --- Parse CLI ---
    let args: Vec<String> = env::args().collect();
    if args.len() != 3 || !(args[1] == "-4" || args[1] == "-6") {
        eprintln!("Usage: {} [-4|-6] ddns.example.com", args.get(0).map(String::as_str).unwrap_or("cf-ddns"));
        exit(2);
    }
    let family = if args[1] == "-4" { Family::V4 } else { Family::V6 };
    let record_name = args[2].clone();

    // --- Logger ---
    let log_path = "./.ddns.log";
    if !Path::new(log_path).exists() {
        // attempt to create so later writes don't fail silently
        let _ = OpenOptions::new().create(true).append(true).open(log_path);
    }
    let mut logger = Logger::new(log_path).expect("cannot open ./.ddns.log for append");

    logger.log(format!("=== DDNS {:?} Update for {} ===", family, record_name));

    // --- Load .auth.env ---
    if !Path::new("./.auth.env").exists() {
        logger.log("❌ Missing ./.auth.env file in working directory");
        exit(1);
    }
	if let Err(e) = dotenvy::from_filename_override(".auth.env") {
        logger.log(format!("❌ Failed to read ./.auth.env: {}", e));
        exit(1);
    }

    // --- Required auth (either token OR email+key) ---
    let cf_api_token = env::var("CF_API_TOKEN").ok();
    let cf_email = env::var("CF_EMAIL").ok();
    let cf_api_key = env::var("CF_API_KEY").ok();

    if cf_api_token.is_none() && (cf_email.is_none() || cf_api_key.is_none()) {
        logger.log("❌ Missing Cloudflare credentials. Provide CF_API_TOKEN or CF_EMAIL + CF_API_KEY in ./.auth.env");
        exit(1);
    }

    // --- Options ---
    let ttl: u32 = env::var("CF_TTL").ok().and_then(|s| s.parse().ok()).unwrap_or(120);
    let proxied: bool = env::var("CF_PROXIED").ok().map(|s| match s.to_lowercase().as_str() {
        "1" | "true" | "yes" | "on" => true,
        _ => false,
    }).unwrap_or(false);
    let api_base = env::var("CF_API_BASE").unwrap_or_else(|_| "https://api.cloudflare.com/client/v4".to_string());

    // Derive zone unless CF_ZONE provided
    let cf_zone = env::var("CF_ZONE").unwrap_or_else(|_| derive_zone(&record_name));

    // --- Current IP ---
    match fetch_current_ip(family) {
        Ok(ip) => {
            match (family, ip) {
                (Family::V4, IpAddr::V4(v4)) => logger.log(format!("Current external IPv4: {}", v4)),
                (Family::V6, IpAddr::V6(v6)) => logger.log(format!("Current external IPv6: {}", v6)),
                (Family::V4, _) => { logger.log("❌ Endpoint returned non-IPv4 address"); exit(1); },
                (Family::V6, _) => { logger.log("❌ Endpoint returned non-IPv6 address"); exit(1); },
            }
        }
        Err(e) => { logger.log(format!("❌ Failed to detect current IP: {}", e)); exit(1); }
    }
    let ip = fetch_current_ip(family).unwrap();

    // --- HTTP client & headers ---
    let client = Client::builder().timeout(Duration::from_secs(20)).build().expect("failed to build HTTP client");
    let mut headers = HeaderMap::new();
    headers.insert(CONTENT_TYPE, HeaderValue::from_static("application/json"));
    if let Some(token) = cf_api_token {
        headers.insert(AUTHORIZATION, HeaderValue::from_str(&format!("Bearer {}", token)).unwrap());
        logger.log("Auth: API Token");
    } else {
        headers.insert("X-Auth-Email", HeaderValue::from_str(cf_email.as_ref().unwrap()).unwrap());
        headers.insert("X-Auth-Key", HeaderValue::from_str(cf_api_key.as_ref().unwrap()).unwrap());
        logger.log("Auth: Global API Key + Email");
    }

    // --- Fetch zone id ---
    let zone_url = format!("{}/zones?name={}", api_base, cf_zone);
    let zone_val: Value = match client.get(&zone_url).headers(headers.clone()).send() {
        Ok(resp) => match resp.error_for_status() {
            Ok(ok) => match ok.json() { Ok(j) => j, Err(e) => { logger.log(format!("❌ Failed to parse zone response: {}", e)); exit(1); } },
            Err(e) => { logger.log(format!("❌ Cloudflare zones lookup failed: {}", e)); exit(1); }
        },
        Err(e) => { logger.log(format!("❌ Request error (zones): {}", e)); exit(1); }
    };
    let zone_id = zone_val["result"][0]["id"].as_str().unwrap_or("").to_string();
    if zone_id.is_empty() {
        logger.log(format!("❌ Failed to retrieve Zone ID for {} (check CF_ZONE)", cf_zone));
        exit(1);
    }
    logger.log(format!("Zone ID: {}", zone_id));

    // --- Fetch record id ---
    let rec_type = match family { Family::V4 => "A", Family::V6 => "AAAA" };
    let rec_qs = format!("name={}&type={}", url_encode(&record_name), rec_type);
    let rec_url = format!("{}/zones/{}/dns_records?{}", api_base, zone_id, rec_qs);
    let rec_val: Value = match client.get(&rec_url).headers(headers.clone()).send() {
        Ok(resp) => match resp.error_for_status() {
            Ok(ok) => match ok.json() { Ok(j) => j, Err(e) => { logger.log(format!("❌ Failed to parse record search: {}", e)); exit(1); } },
            Err(e) => { logger.log(format!("❌ Record search failed: {}", e)); exit(1); }
        },
        Err(e) => { logger.log(format!("❌ Request error (dns_records search): {}", e)); exit(1); }
    };
    let record_id = rec_val["result"][0]["id"].as_str().unwrap_or("").to_string();
    if record_id.is_empty() {
        logger.log(format!("❌ Failed to find DNS record for {} ({})", record_name, rec_type));
        exit(1);
    }
    logger.log(format!("Record ID: {}", record_id));

    // --- Current record content ---
    let record_get_url = format!("{}/zones/{}/dns_records/{}", api_base, zone_id, record_id);
    let rec_get: Value = match client.get(&record_get_url).headers(headers.clone()).send() {
        Ok(resp) => match resp.error_for_status() {
            Ok(ok) => match ok.json() { Ok(j) => j, Err(e) => { logger.log(format!("❌ Failed to parse record get: {}", e)); exit(1); } },
            Err(e) => { logger.log(format!("❌ Record get failed: {}", e)); exit(1); }
        },
        Err(e) => { logger.log(format!("❌ Request error (dns_record get): {}", e)); exit(1); }
    };
    let current_ip = rec_get["result"]["content"].as_str().unwrap_or("");

    if current_ip == ip.to_string() {
        logger.log(format!("✅ No update needed — {} already points to {}", record_name, ip));
        exit(0);
    }
    logger.log(format!("🔁 Updating record: {} → {}", current_ip, ip));

    // --- Update record ---
    let body = serde_json::json!({
        "type": rec_type,
        "name": record_name,
        "content": ip.to_string(),
        "ttl": ttl,
        "proxied": proxied,
    });

    let upd_url = format!("{}/zones/{}/dns_records/{}", api_base, zone_id, record_id);
    let upd_val: Value = match client.put(&upd_url).headers(headers.clone()).json(&body).send() {
        Ok(resp) => match resp.json() { Ok(j) => j, Err(e) => { logger.log(format!("❌ Failed to parse update response: {}", e)); exit(1); } },
        Err(e) => { logger.log(format!("❌ Request error (update): {}", e)); exit(1); }
    };

    let success = upd_val["success"].as_bool().unwrap_or(false);
    if success {
        logger.log(format!("✅ Updated {} → {}", record_name, ip));
        logger.log("=== Update complete ===");
        exit(0);
    } else {
        logger.log("❌ Failed to update DNS record:");
        // Try to print errors array if present
        if let Some(errors) = upd_val["errors"].as_array() {
            for e in errors { logger.log(format!("  - {}", e)); }
        } else {
            logger.log(format!("  raw: {}", upd_val));
        }
        exit(1);
    }
}

fn fetch_current_ip(family: Family) -> Result<IpAddr, String> {
    let endpoint = match family {
        Family::V4 => env::var("IPV4_ENDPOINT").unwrap_or_else(|_| "https://ipv4.icanhazip.com".to_string()),
        Family::V6 => env::var("IPV6_ENDPOINT").unwrap_or_else(|_| "https://ipv6.icanhazip.com".to_string()),
    };
    let client = Client::builder().timeout(Duration::from_secs(10)).build().map_err(|e| e.to_string())?;
    let body = client
        .get(endpoint)
        .send().map_err(|e| e.to_string())?
        .error_for_status().map_err(|e| e.to_string())?
        .text().map_err(|e| e.to_string())?;
    let trimmed = body.trim();
    let ip: IpAddr = trimmed.parse().map_err(|_| format!("Invalid IP address detected: '{}'", trimmed))?;
    match (family, ip) {
        (Family::V4, IpAddr::V4(_)) | (Family::V6, IpAddr::V6(_)) => Ok(ip),
        (Family::V4, _) => Err("expected IPv4 from endpoint".into()),
        (Family::V6, _) => Err("expected IPv6 from endpoint".into()),
    }
}

fn derive_zone(record_name: &str) -> String {
    // Mirrors bash: ${RECORD_NAME#*.} — drop first label. Works for single subdomain.
    // If you have deeper subdomains, set CF_ZONE explicitly in ./.auth.env
    match record_name.split_once('.') { Some((_, rest)) => rest.to_string(), None => record_name.to_string() }
}

fn url_encode(s: &str) -> String {
    percent_encoding::utf8_percent_encode(s, percent_encoding::NON_ALPHANUMERIC).to_string()
}

fn chrono_like_now() -> String {
    // Minimal, to avoid pulling chrono: YYYY-MM-DD HH:MM:SS localtime
    use std::time::{SystemTime, UNIX_EPOCH};
    let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default();
    // This is a naive localtime formatter using libc where available; fall back to UTC if not.
    #[cfg(unix)]
    {
        use std::fmt::Write as _;
        use libc::{localtime_r, time_t};
        use std::mem::MaybeUninit;
        let secs = now.as_secs() as time_t;
        let mut tm = MaybeUninit::<libc::tm>::uninit();
        unsafe {
            localtime_r(&secs, tm.as_mut_ptr());
            let tm = tm.assume_init();
            let (year, mon, mday, hour, min, sec) = (tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday, tm.tm_hour, tm.tm_min, tm.tm_sec);
            let mut out = String::new();
            let _ = write!(&mut out, "{:04}-{:02}-{:02} {:02}:{:02}:{:02}", year, mon, mday, hour, min, sec);
            return out;
        }
    }
    #[cfg(not(unix))]
    {
        // best-effort UTC fallback
        let secs = now.as_secs();
        let dt = time::OffsetDateTime::from_unix_timestamp(secs as i64).unwrap_or(time::OffsetDateTime::UNIX_EPOCH);
        return dt.format(&time::format_description::parse("[year]-[month]-[day] [hour]:[minute]:[second]").unwrap()).unwrap();
    }
}

// Minimal percent-encoding table without adding a new crate if percent_encoding isn't desired.
// If you don't want to depend on percent-encoding, replace url_encode() with a trivial replace of spaces, etc.
// This program currently relies on percent-encoding, add to Cargo.toml:
// percent-encoding = "2"
