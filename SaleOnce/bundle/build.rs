use sha2::{Digest, Sha256};
use std::{fs::File, io};

fn main() -> io::Result<()> {
    println!("cargo:rerun-if-changed=payload.zip");
    println!("cargo:rerun-if-changed=VERSION");
    let mut sha = Sha256::new();
    io::copy(&mut File::open("payload.zip")?, &mut sha)?;
    println!("cargo:rustc-env=PAYLOAD_SHA256={:x}", sha.finalize());
    Ok(())
}
