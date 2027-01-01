//! The stock updater downloads this file, not the extracted desktop.
//! After replacing ourselves we forward its handshake unchanged.
#![cfg_attr(not(test), windows_subsystem = "windows")]

mod archive;

use std::{
    env, fs,
    fs::{File, OpenOptions},
    io,
    os::windows::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
    process::{self, Command, Stdio},
    time::{SystemTime, UNIX_EPOCH},
};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

fn version() -> Result<&'static str> {
    let value = include_str!("../VERSION").trim();
    let numbers = value.strip_prefix('v').ok_or("Expected vX.Y.Z")?;
    if numbers.split('.').count() != 3
        || !numbers
            .split('.')
            .all(|s| s.bytes().all(|b| b.is_ascii_digit()) && s.parse::<u32>().is_ok())
    {
        return Err("Expected vX.Y.Z".into());
    }
    Ok(value)
}

fn worker_name(exe: &str) -> Result<String> {
    let lower = exe.to_ascii_lowercase();
    let pos = lower
        .find("-rust-")
        .ok_or("Expected a GhostSoulM-Rust-*.exe file name")?;
    if !lower.ends_with(".exe") {
        return Err("Expected a Windows executable".into());
    }
    let mut worker = exe.to_owned();
    worker.replace_range(pos..pos + 6, "-Gems-");
    Ok(worker)
}

fn valid_stage(value: &str) -> bool {
    value
        .strip_prefix(".ghost-update-")
        .is_some_and(|s| s.len() == 32 && s.bytes().all(|b| b.is_ascii_hexdigit()))
}

fn regular(path: &Path, dir: bool) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(m) if m.file_attributes() & 0x400 != 0 || m.is_dir() != dir => Err(format!(
            "Refusing link or unexpected file type at {}",
            path.display()
        )
        .into()),
        Ok(_) => Ok(true),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e.into()),
    }
}

fn lock(home: &Path) -> io::Result<File> {
    // FILE_FLAG_DELETE_ON_CLOSE lets Windows clear the lock even on termination.
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .share_mode(0)
        .custom_flags(0x04000000)
        .open(home.join(".ghost-bundle.lock"))
}

struct Install {
    stage: PathBuf,
    backup: PathBuf,
    reverse: Vec<(PathBuf, PathBuf)>,
    committed: bool,
}

impl Install {
    fn new(home: &Path, version: &str) -> Result<Self> {
        let stamp = SystemTime::now().duration_since(UNIX_EPOCH)?.as_nanos();
        let id = format!("{version}-{}-{stamp}", process::id());
        let stage = home.join(format!(".ghost-stage-{id}"));
        let backup = home.join(format!(".ghost-backup-{id}"));
        fs::create_dir(&stage)?;
        if let Err(e) = fs::create_dir(&backup) {
            let _ = fs::remove_dir(&stage);
            return Err(e.into());
        }
        Ok(Self {
            stage,
            backup,
            reverse: Vec::with_capacity(6),
            committed: false,
        })
    }

    fn relocate(&mut self, from: PathBuf, to: PathBuf) -> Result<()> {
        if to.try_exists()? {
            return Err(format!("Unexpected existing target {}", to.display()).into());
        }
        fs::rename(&from, &to)
            .map_err(|e| format!("Cannot move {} to {} ({e})", from.display(), to.display()))?;
        self.reverse.push((to, from));
        Ok(())
    }

    fn replace(&mut self, source: &str, dest: &Path, directory: bool) -> Result<()> {
        if regular(dest, directory)? {
            let name = dest.file_name().ok_or("Missing destination file name")?;
            self.relocate(dest.to_path_buf(), self.backup.join(name))?;
        }
        self.relocate(self.stage.join(source), dest.to_path_buf())
    }
}

impl Drop for Install {
    fn drop(&mut self) {
        if !self.committed {
            let mut failed = false;
            for (current, previous) in self.reverse.iter().rev() {
                if previous.try_exists().unwrap_or(true) || fs::rename(current, previous).is_err() {
                    eprintln!(
                        "Recovery needed for {} at {}",
                        previous.display(),
                        current.display()
                    );
                    failed = true;
                }
            }
            if failed {
                // Preserve every copy if manual recovery is necessary.
                return;
            }
            let _ = fs::remove_dir(&self.backup);
        }
        if let Err(e) = fs::remove_dir_all(&self.stage) {
            eprintln!(
                "Cannot remove staging directory {} ({e})",
                self.stage.display()
            );
        }
    }
}

fn install(version: &str, sale: &str, args: &[String], only: bool) -> Result<i32> {
    let exe = env::current_exe()?;
    let home = exe.parent().ok_or("Missing application directory")?;
    let worker = worker_name(
        exe.file_name()
            .and_then(|n| n.to_str())
            .ok_or("Invalid executable name")?,
    )?;
    for dir in ["models", "runtime", "templates_creator"] {
        if !regular(&home.join(dir), true)? {
            return Err(format!("Missing GhostSoulM directory {dir}").into());
        }
    }
    if !regular(&exe, false)? {
        return Err("Missing bundle executable".into());
    }

    let guard = lock(home)?;
    let mut tx = Install::new(home, version)?;
    archive::unpack(sale, Some(&tx.stage))?;
    tx.replace(sale, &home.join(sale), true)?;
    tx.replace("Worker.exe", &home.join(worker), false)?;
    // Moving the live image on the same volume keeps the old handle valid.
    // This is the last change, so Desktop.exe always sees the complete payload.
    tx.replace("Desktop.exe", &exe, false)?;
    if only {
        tx.committed = true;
        println!("Installed {version}, backup at {}", tx.backup.display());
        return Ok(0);
    }

    let mut desktop = Command::new(&exe)
        .args(args)
        .current_dir(home)
        .stdin(Stdio::null())
        .stdout(Stdio::inherit())
        .stderr(Stdio::inherit())
        .spawn()?;
    // Once spawned, the stock updater owns handshake verification and rollback
    // of its executable. Do not undo a later update when this UI eventually exits.
    tx.committed = true;
    drop(tx);
    drop(guard);
    Ok(desktop.wait()?.code().unwrap_or(1))
}

fn run() -> Result<i32> {
    let version = version()?;
    let sale = format!("SaleOnce-{version}");
    let args: Vec<_> = env::args().skip(1).collect();
    match args.as_slice() {
        [worker, probe] if worker == "--worker" && probe == "update-probe" => {
            println!("GhostSoulM-Rust {version}");
            Ok(0)
        }
        [mode] if mode == "--verify-bundle" => {
            let (count, bytes) = archive::unpack(&sale, None)?;
            println!(
                "Verified {version}, {count} entries, {bytes} bytes, SHA-256 {}",
                env!("PAYLOAD_SHA256")
            );
            Ok(0)
        }
        [mode] if mode == "--install-only" => install(version, &sale, &args, true),
        [mode, stage] if mode == "--after-update" && valid_stage(stage) => {
            install(version, &sale, &args, false)
        }
        [] => install(version, &sale, &args, false),
        _ => Err("Unsupported bundle arguments".into()),
    }
}

fn main() {
    let result = match run() {
        Ok(code) => code,
        Err(e) => {
            eprintln!("GhostSoulM bundle failed ({e})");
            1
        }
    };
    process::exit(result);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paths_and_flags() {
        assert_eq!(
            worker_name("GhostSoulM-rUsT-v0.2.4.exe").unwrap(),
            "GhostSoulM-Gems-v0.2.4.exe"
        );
        assert!(worker_name("Desktop.exe").is_err());
        assert!(valid_stage(
            ".ghost-update-0123456789abcdef0123456789ABCDEF"
        ));
        assert!(!valid_stage(".ghost-update-../bad"));
    }

    #[test]
    fn rollback_restores_existing_files_and_directories() -> Result<()> {
        let base = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join(format!("rollback-test-{}", process::id()));
        fs::create_dir(&base)?;
        let old_sale = base.join("SaleOnce-test");
        fs::create_dir(&old_sale)?;
        fs::write(old_sale.join("original.txt"), "keep me")?;
        let old_worker = base.join("worker.txt");
        fs::write(&old_worker, "old worker")?;
        {
            let guard = lock(&base)?;
            assert!(lock(&base).is_err());
            let mut tx = Install::new(&base, "test")?;
            fs::create_dir(tx.stage.join("new"))?;
            tx.replace("new", &old_sale, true)?;
            // The worker's backup succeeds but the missing replacement fails.
            assert!(tx.replace("missing", &old_worker, false).is_err());
            drop(tx);
            drop(guard);
        }
        assert_eq!(
            fs::read_to_string(old_sale.join("original.txt"))?,
            "keep me"
        );
        assert_eq!(fs::read_to_string(&old_worker)?, "old worker");
        assert_eq!(fs::read_dir(&base)?.count(), 2);
        fs::remove_dir_all(base)?;
        Ok(())
    }
}
