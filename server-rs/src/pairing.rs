//! One-time pairing codes, LAN address selection and QR rendering.

use std::time::{Duration, Instant};

use qrcode::types::Color;
use qrcode::QrCode;
use rand::Rng;

pub const ALPHABET: &[u8] = b"ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
pub const CODE_LENGTH: usize = 8;
pub const CODE_TTL_SECONDS: u64 = 10 * 60;

/// Return non-loopback IPv4 addresses, preserving interface order.
pub fn local_ipv4_addresses() -> Vec<String> {
    let mut addresses = Vec::new();
    let Ok(interfaces) = if_addrs::get_if_addrs() else {
        return addresses;
    };
    for interface in interfaces {
        if let if_addrs::IfAddr::V4(v4) = interface.addr {
            if v4.ip.is_loopback() {
                continue;
            }
            let text = v4.ip.to_string();
            if !addresses.contains(&text) {
                addresses.push(text);
            }
        }
    }
    addresses
}

fn private_rank(address: &str) -> Option<u8> {
    if address.starts_with("192.168.") {
        return Some(0);
    }
    if address.starts_with("10.") {
        return Some(1);
    }
    let parts: Vec<&str> = address.split('.').collect();
    if parts.len() == 4 && parts[0] == "172" {
        if let Ok(second) = parts[1].parse::<u8>() {
            if (16..=31).contains(&second) {
                return Some(2);
            }
        }
    }
    None
}

/// Pick the address most likely reachable from a phone on the LAN.
pub fn preferred_ipv4(addresses: &[String]) -> String {
    for rank in 0..3 {
        for address in addresses {
            if private_rank(address) == Some(rank) {
                return address.clone();
            }
        }
    }
    addresses
        .first()
        .cloned()
        .unwrap_or_else(|| "127.0.0.1".to_string())
}

pub struct PairingManager {
    pub ttl: Duration,
    pub code: String,
    pub expires_at: Option<Instant>,
}

impl Default for PairingManager {
    fn default() -> Self {
        Self::new(Duration::from_secs(CODE_TTL_SECONDS))
    }
}

impl PairingManager {
    pub fn new(ttl: Duration) -> Self {
        Self {
            ttl,
            code: String::new(),
            expires_at: None,
        }
    }

    pub fn generate(&mut self) -> String {
        let mut rng = rand::thread_rng();
        self.code = (0..CODE_LENGTH)
            .map(|_| ALPHABET[rng.gen_range(0..ALPHABET.len())] as char)
            .collect();
        self.expires_at = Some(Instant::now() + self.ttl);
        self.code.clone()
    }

    /// Check and burn the current code.
    pub fn consume(&mut self, code: &str) -> bool {
        let Some(expires_at) = self.expires_at else {
            return false;
        };
        if self.code.is_empty() || Instant::now() > expires_at {
            return false;
        }
        if code.is_empty() || !constant_time_eq(&code.to_uppercase(), &self.code) {
            return false;
        }
        self.code.clear();
        self.expires_at = None;
        true
    }

    pub fn remaining_seconds(&self) -> u64 {
        match self.expires_at {
            Some(expires_at) => expires_at
                .saturating_duration_since(Instant::now())
                .as_secs(),
            None => 0,
        }
    }

    pub fn payload(&self, port: u16) -> String {
        let hosts = local_ipv4_addresses();
        let host_part = if hosts.is_empty() {
            "127.0.0.1".to_string()
        } else {
            hosts.join(",")
        };
        format!(
            "feltdeck://pair?hosts={host_part}&port={port}&code={}",
            self.code
        )
    }

    pub fn web_url(&self, host: &str, web_port: u16, ws_port: u16) -> String {
        format!("http://{host}:{web_port}/?code={}&ws={ws_port}", self.code)
    }

    pub fn print_qr_and_code(&self, port: u16, scheme: &str, web_port: u16) {
        let payload = self.payload(port);
        let hosts = local_ipv4_addresses();
        let primary = preferred_ipv4(&hosts);
        let web_url = self.web_url(&primary, web_port, port);

        println!("Feltdeck pairing code: {}", self.code);
        println!("Pair payload: {payload}");
        println!("Web UI: {web_url}");
        for host in &hosts {
            if host != &primary {
                println!("Web UI: {}", self.web_url(host, web_port, port));
            }
        }
        println!("WebSocket: {scheme}://{primary}:{port}");
        for line in qr_halfblock_lines(&web_url, 1) {
            println!("{line}");
        }
    }

    pub fn print_fresh_code(&self) {
        println!("Feltdeck pairing code: {}", self.code);
    }
}

fn constant_time_eq(left: &str, right: &str) -> bool {
    let left = left.as_bytes();
    let right = right.as_bytes();
    if left.len() != right.len() {
        return false;
    }
    let mut difference = 0u8;
    for (a, b) in left.iter().zip(right) {
        difference |= a ^ b;
    }
    difference == 0
}

/// Render a compact UTF-8 half-block QR code with a quiet border.
pub fn qr_halfblock_lines(data: &str, border: usize) -> Vec<String> {
    let Ok(code) = QrCode::new(data.as_bytes()) else {
        return Vec::new();
    };
    let width = code.width();
    let colors = code.to_colors();
    if colors.len() != width * width {
        // Defensive: newer qrcode versions could include a quiet zone.
        return Vec::new();
    }
    let side = width + border * 2;
    let mut matrix = vec![vec![false; side]; side];
    for y in 0..width {
        for x in 0..width {
            matrix[y + border][x + border] = colors[y * width + x] == Color::Dark;
        }
    }

    let mut lines = Vec::with_capacity(side.div_ceil(2));
    for row in (0..side).step_by(2) {
        let top = &matrix[row];
        let empty = vec![false; side];
        let bottom = if row + 1 < side {
            &matrix[row + 1]
        } else {
            &empty
        };
        let mut line = String::with_capacity(side);
        for (t, b) in top.iter().zip(bottom) {
            line.push(match (t, b) {
                (true, true) => ' ',
                (true, false) => '▄',
                (false, true) => '▀',
                (false, false) => '█',
            });
        }
        lines.push(line);
    }
    lines
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preferred_ipv4_order_matches_python() {
        let addresses = vec![
            "172.20.1.2".to_string(),
            "10.1.2.3".to_string(),
            "192.168.1.40".to_string(),
            "192.168.1.41".to_string(),
        ];
        assert_eq!(preferred_ipv4(&addresses), "192.168.1.40");
        assert_eq!(
            preferred_ipv4(&["172.20.1.2".into(), "172.16.0.5".into()]),
            "172.20.1.2"
        );
        assert_eq!(preferred_ipv4(&["203.0.113.5".into()]), "203.0.113.5");
        assert_eq!(preferred_ipv4(&[]), "127.0.0.1");
    }

    #[test]
    fn codes_are_eight_chars_and_burn_once() {
        let mut manager = PairingManager::default();
        let code = manager.generate();
        assert_eq!(code.len(), CODE_LENGTH);
        assert!(!manager.consume("WRONG123"));
        assert!(manager.consume(&code.to_lowercase()));
        assert!(!manager.consume(&code));
    }

    #[test]
    fn qr_lines_use_half_blocks() {
        let lines = qr_halfblock_lines("http://192.168.1.10:8766/?code=ABCD2345&ws=8765", 1);
        assert!(!lines.is_empty());
        assert!(lines
            .iter()
            .all(|line| line.chars().all(|c| matches!(c, ' ' | '▀' | '▄' | '█'))));
    }
}
