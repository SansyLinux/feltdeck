//! Allowlisted action launching.

use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};

use crate::config::ActionConfig;

/// Start the configured argv without a shell. Returns `(ok, error)`.
pub fn launch(action: &ActionConfig) -> (bool, Option<String>) {
    if action.argv.is_empty() {
        return (false, Some("action has an empty argv".to_string()));
    }
    let mut command = Command::new(&action.argv[0]);
    command
        .args(&action.argv[1..])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    // Equivalent of Python's start_new_session=True.
    unsafe {
        command.pre_exec(|| {
            if libc::setsid() == -1 {
                return Err(std::io::Error::last_os_error());
            }
            Ok(())
        });
    }
    match command.spawn() {
        Ok(_) => (true, None),
        Err(err) => (false, Some(err.to_string())),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn launches_allowlisted_argv() {
        let action = ActionConfig {
            id: "true".into(),
            label: "True".into(),
            icon: None,
            argv: vec!["true".into()],
        };
        let (ok, error) = launch(&action);
        assert!(ok);
        assert!(error.is_none());
    }

    #[test]
    fn empty_argv_is_rejected() {
        let action = ActionConfig {
            id: "empty".into(),
            label: "Empty".into(),
            icon: None,
            argv: Vec::new(),
        };
        let (ok, error) = launch(&action);
        assert!(!ok);
        assert_eq!(error.as_deref(), Some("action has an empty argv"));
    }
}
