use sha2::{Digest, Sha256};
use std::{
    collections::HashSet,
    fs::{self, OpenOptions},
    io::{self, Cursor, Read},
    path::Path,
};
use zip::{CompressionMethod, ZipArchive};

use super::Result;

const PAYLOAD: &[u8] = include_bytes!("../payload.zip");
const DIGEST: &str = env!("PAYLOAD_SHA256");
const MAX_EXPANDED: u64 = 768 * 1024 * 1024;
const MAX_ENTRIES: usize = 25000;

fn valid_part(s: &str) -> bool {
    if s.is_empty()
        || s.ends_with(['.', ' '])
        || s.chars()
            .any(|c| c.is_control() || "\\/:*?\"<>|".contains(c))
    {
        return false;
    }
    let stem = s.split('.').next().unwrap().trim_end().to_ascii_uppercase();
    if matches!(
        stem.as_str(),
        "CON" | "NUL" | "AUX" | "PRN" | "CONIN$" | "CONOUT$"
    ) {
        return false;
    }
    for prefix in ["COM", "LPT"] {
        if let Some(digit) = stem.strip_prefix(prefix) {
            if digit.chars().count() == 1 && "0123456789¹²³".contains(digit) {
                return false;
            }
        }
    }
    true
}

fn validate_name(name: &str, dir: bool, sale: &str) -> bool {
    let Some(path) = (if dir {
        name.strip_suffix('/')
    } else {
        Some(name)
    }) else {
        return false;
    };
    let mut parts = path.split('/');
    let root = parts.next().unwrap();
    if root == sale {
        (dir || path != sale) && parts.all(valid_part)
    } else {
        !dir && matches!(path, "Desktop.exe" | "Worker.exe")
    }
}

pub(super) fn unpack(sale: &str, stage: Option<&Path>) -> Result<(usize, u64)> {
    // The outer GitHub digest is checked by the stock updater. This separate
    // checksum also detects corruption when the bundle is used offline.
    if format!("{:x}", Sha256::digest(PAYLOAD)) != DIGEST {
        return Err("Embedded payload SHA-256 mismatch".into());
    }
    process(PAYLOAD, sale, stage)
}

fn process(payload: &[u8], sale: &str, stage: Option<&Path>) -> Result<(usize, u64)> {
    // Only a plain, single-volume ZIP is needed. Reject duplicate central
    // directory names (zip stores the last entry when keys are identical).
    let zip_end = payload.len().checked_sub(22).ok_or("Truncated ZIP")?;
    let footer = &payload[zip_end..];
    if footer[..8] != *b"PK\x05\x06\x00\x00\x00\x00" || footer[20..] != [0, 0] {
        return Err("Expected single-volume ZIP with no comment".into());
    }
    let count = u16::from_le_bytes([footer[10], footer[11]]) as usize;
    if count > MAX_ENTRIES || footer[8..10] != footer[10..12] {
        return Err("Unsupported ZIP entry count".into());
    }
    let mut archive = ZipArchive::new(Cursor::new(payload))?;
    if archive.len() != count || archive.offset() != 0 {
        return Err("Invalid ZIP directory or duplicate entry".into());
    }
    let mut names = HashSet::new();
    let mut total = 0u64;
    let mut sale_content = false;
    for i in 0..count {
        let mut entry = archive.by_index(i)?;
        let name = entry.name().to_owned();
        if entry.is_symlink()
            || entry.encrypted()
            || entry.name_raw() != name.as_bytes()
            || !matches!(
                entry.compression(),
                CompressionMethod::Deflated | CompressionMethod::Stored
            )
            || entry.enclosed_name().is_none()
            || !validate_name(&name, entry.is_dir(), sale)
            || !names.insert(name.trim_end_matches('/').to_lowercase())
        {
            return Err(format!("Unsafe or duplicate payload entry {name:?}").into());
        }
        let size = entry.size();
        if size > MAX_EXPANDED - total {
            return Err("Expanded bundle exceeds limit".into());
        }
        total += size;
        let output = stage.map(|p| p.join(&name));
        if entry.is_dir() {
            if size != 0 {
                return Err("Directory contains data".into());
            }
            if let Some(path) = output {
                fs::create_dir_all(path)?;
            }
            continue;
        }
        if name.contains('/') {
            sale_content |= size != 0;
        } else if size == 0 {
            return Err(format!("Empty executable {name}").into());
        }
        // Reading to EOF verifies each entry's CRC. Cap output even if the
        // local header advertises a misleading uncompressed size.
        let mut input = (&mut entry).take(size + 1);
        let written = if let Some(path) = output {
            fs::create_dir_all(path.parent().ok_or("Missing stage directory")?)?;
            let mut file = OpenOptions::new().create_new(true).write(true).open(path)?;
            io::copy(&mut input, &mut file)?
        } else {
            io::copy(&mut input, &mut io::sink())?
        };
        if written != size {
            return Err(format!("Incorrect size for {name}").into());
        }
    }
    if !sale_content || !names.contains("desktop.exe") || !names.contains("worker.exe") {
        return Err("Incomplete installation payload".into());
    }
    Ok((count, total))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn archive(extra: &[&str]) -> Vec<u8> {
        use std::io::Write;
        use zip::{write::SimpleFileOptions, ZipWriter};
        let mut zip = ZipWriter::new(Cursor::new(Vec::new()));
        let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Stored);
        for path in ["Desktop.exe", "Worker.exe", "SaleOnce-test/a.py"]
            .into_iter()
            .chain(extra.iter().copied())
        {
            zip.start_file(path, opts).unwrap();
            zip.write_all(b"dummy bytes").unwrap();
        }
        zip.finish().unwrap().into_inner()
    }

    #[test]
    fn verify_rejects_corruption_and_collisions() {
        let mut zip = archive(&[]);
        assert_eq!(process(&zip, "SaleOnce-test", None).unwrap(), (3, 33));
        assert!(process(&zip, "SaleOnce-other", None).is_err());
        let idx = zip.windows(11).position(|w| w == b"dummy bytes").unwrap();
        zip[idx] ^= 1;
        assert!(process(&zip, "SaleOnce-test", None).is_err());
        for name in [
            "SaleOnce-test/A.PY",
            "SaleOnce-test/../outside",
            "other.exe",
        ] {
            assert!(process(&archive(&[name]), "SaleOnce-test", None).is_err());
        }
    }

    #[test]
    fn windows_paths() {
        let sale = "SaleOnce-v0.2.6";
        for bad in [
            "..",
            "../x",
            "a/../../x",
            ".hidden/../x",
            "a//b",
            "C:/temp",
            "\\\\share",
            "a\\b",
            "file:stream",
            "nul.py",
            "CoM¹.txt",
            "con .py",
            "name.",
            "name ",
            "/x",
            "./x",
        ] {
            assert!(
                !validate_name(&format!("{sale}/{bad}"), false, sale),
                "{bad}"
            );
        }
        assert!(!validate_name("Desktop.exe/anything", false, sale));
        assert!(!validate_name("SaleOnce-v0.2.4/old", false, sale));
        assert!(validate_name("SaleOnce-v0.2.6/ภาษาไทย/a.py", false, sale));
    }
}
