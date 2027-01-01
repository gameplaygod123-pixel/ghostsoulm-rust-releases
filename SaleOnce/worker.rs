//! Desktop helper for the verified single-round and timed sale commands.
use std::{env,fs,io,process::{Command,Stdio,ExitCode},os::windows::process::CommandExt};

fn work() -> io::Result<i32> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    if args.get(0).and_then(|a| a.to_str())!=Some("--worker") ||
       args.get(1).and_then(|a| a.to_str())!=Some("trade") {
        eprintln!("เปิดงานผ่านแท็บขายกล่องใน Ghost Soul M");
        return Ok(2)
    }
    let home=env::current_exe()?.parent().unwrap().to_path_buf();
    let version=include_str!("bundle/VERSION").trim();
    let dir=home.join(format!("SaleOnce-{version}"));
    #[cfg(sale_test)]
    {
        let _=fs::write(home.join("test-route.txt"),format!("{args:?}"));
        println!("TEST ROUTE OK • ทดสอบปุ่มขายเท่านั้น ไม่มีการยืนยันซื้อขาย");
        if !dir.join("once").join("simulation.py").is_file() { return Ok(0); }
    }
    let runtime=dir.join("python");
    let app=dir.join("once");
    #[cfg(sale_test)]
    let entry=app.join("simulation.py");
    #[cfg(not(sale_test))]
    let entry=app.join("desktop_worker.py");
    let python=runtime.join("python.exe");
    if !python.is_file() || !entry.is_file() {
        eprintln!("ไม่มีไฟล์ SaleOnce หยุดโดยไม่เริ่มซื้อขาย");
        return Ok(2)
    }
    let real=fs::canonicalize(&home)?;
    if !fs::canonicalize(&entry)?.starts_with(&real) || !fs::canonicalize(&python)?.starts_with(&real) {
        return Ok(2)
    }
    let status=Command::new(python)
        .args(["-I","-B","-X","utf8","-u"]).arg(entry).args(args)
        .current_dir(&home).stdin(Stdio::null()).stdout(Stdio::inherit()).stderr(Stdio::inherit())
        .creation_flags(0x08000000).status()?;
    Ok(status.code().unwrap_or(1))
}
fn main()->ExitCode {
    match work() {
        Ok(0)=>ExitCode::SUCCESS,
        Ok(_)=>ExitCode::FAILURE,
        Err(e)=>{eprintln!("เปิดโหมดขายรอบเดียวไม่สำเร็จ {e}");ExitCode::FAILURE}
    }
}
