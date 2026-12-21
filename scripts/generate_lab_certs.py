"""Generate an internal mTLS PKI (CA + Master + Site A/B Gateways + Agent certs) for lab/air-gapped deployments.

Writes all key material into gitignored `certs/` (never commit private keys to Git).
"""

from __future__ import annotations

import argparse
import ipaddress
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _gen_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _write_pem(path: Path, data: bytes, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if private:
        try:
            path.chmod(0o600)
        except OSError:
            pass


def generate_pki(out_dir: Path, days: int = 365) -> dict[str, str]:
    now = datetime.now(UTC)
    ca_key = _gen_key()
    ca_name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ComputeGrid AI Lab PKI"),
            x509.NameAttribute(NameOID.COMMON_NAME, "ComputeGrid-Internal-Root-CA"),
        ]
    )
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days * 3))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    _write_pem(out_dir / "ca.crt", ca_cert.public_bytes(serialization.Encoding.PEM))
    _write_pem(
        out_dir / "ca.key",
        ca_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
        private=True,
    )

    def _issue(
        filename_prefix: str,
        common_name: str,
        dns_names: list[str],
        ip_addrs: list[str],
        is_server: bool,
        is_client: bool,
    ) -> None:
        key = _gen_key()
        subj = x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ComputeGrid AI Lab"),
                x509.NameAttribute(NameOID.COMMON_NAME, common_name),
            ]
        )
        san_entries: list[x509.GeneralName] = [x509.DNSName(d) for d in dns_names]
        for ip in ip_addrs:
            san_entries.append(x509.IPAddress(ipaddress.ip_address(ip)))

        eku = []
        if is_server:
            eku.append(ExtendedKeyUsageOID.SERVER_AUTH)
        if is_client:
            eku.append(ExtendedKeyUsageOID.CLIENT_AUTH)

        builder = (
            x509.CertificateBuilder()
            .subject_name(subj)
            .issuer_name(ca_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=days))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage(eku), critical=False)
        )
        if san_entries:
            builder = builder.add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        cert = builder.sign(ca_key, hashes.SHA256())
        _write_pem(out_dir / f"{filename_prefix}.crt", cert.public_bytes(serialization.Encoding.PEM))
        _write_pem(
            out_dir / f"{filename_prefix}.key",
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
            private=True,
        )

    _issue(
        "master",
        "computegrid-master",
        dns_names=["192-168-2-210.sslip.io", "192.168.2.210.nip.io", "backend", "localhost"],
        ip_addrs=["192.168.2.210", "127.0.0.1"],
        is_server=True,
        is_client=False,
    )
    _issue(
        "gateway-SITE-A",
        "gateway-SITE-A",
        dns_names=["gateway-site-a", "gateway", "cg-site-a", "localhost"],
        ip_addrs=["127.0.0.1"],
        is_server=True,
        is_client=True,
    )
    _issue(
        "gateway-SITE-B",
        "gateway-SITE-B",
        dns_names=["gateway-site-b", "gateway", "cg-site-b", "localhost"],
        ip_addrs=["127.0.0.1"],
        is_server=True,
        is_client=True,
    )
    _issue(
        "endpoint-client",
        "computegrid-endpoint",
        dns_names=["localhost"],
        ip_addrs=["127.0.0.1"],
        is_server=False,
        is_client=True,
    )
    return {"ca_cert": str(out_dir / "ca.crt"), "out_dir": str(out_dir)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate internal mTLS certificates for ComputeGrid AI.")
    parser.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "certs")
    parser.add_argument("--days", type=int, default=365)
    args = parser.parse_args()
    res = generate_pki(args.out_dir, days=args.days)
    print(f"[OK] Generated internal mTLS PKI in {res['out_dir']} (CA: {res['ca_cert']})")


if __name__ == "__main__":
    main()
