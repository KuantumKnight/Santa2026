use sha2::{Digest, Sha256};
use std::fs;

fn main() {
    let mut hash = Sha256::new();
    for file in [
        "build.rs",
        "Cargo.toml",
        "Cargo.lock",
        "src/main.rs",
        "src/closure.rs",
        "src/graph.rs",
        "src/recipes.rs",
        "src/search.rs",
        "../Cargo.toml",
        "../src/lib.rs",
    ] {
        println!("cargo:rerun-if-changed={file}");
        hash.update(file);
        hash.update(Sha256::digest(fs::read(file).unwrap()));
    }
    println!("cargo:rustc-env=SANTA_BUILD={:x}", hash.finalize());
}
