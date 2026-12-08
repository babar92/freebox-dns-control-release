"""Parse nmap -O output into concise OS and port summaries."""


def parse_nmap_output(output: str) -> dict:
    """Return concise OS info (single line) and open ports from nmap output."""
    os_guess: str | None = None
    ports: list[str] = []
    services: list[str] = []
    in_service_table = False

    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        # Table PORT/STATE/SERVICE/VERSION (nmap -sV)
        if "PORT" in line and "STATE" in line and "SERVICE" in line:
            in_service_table = True
            continue
        if in_service_table:
            if "/tcp" in line or "/udp" in line:
                parts = line.split()
                # 443/tcp open ssl/https Apache httpd 2.4.41
                if len(parts) >= 3:
                    ports.append(parts[0])
                    if len(parts) >= 4 and parts[3] != "closed":
                        services.append(f"{parts[0]} {parts[3]}" + (" " + " ".join(parts[4:]) if len(parts) > 4 else ""))
                continue
            if line.startswith("Service Info:") or "Nmap done" in line or line.startswith("Service detection"):
                in_service_table = False
                continue
            if line and ("/tcp" not in line and "/udp" not in line) and ("open" in line or "closed" in line or "filtered" in line):
                continue
            in_service_table = False

        # Open ports (sans table -sV)
        if "/tcp" in line and "open" in line:
            parts = line.split()
            if parts:
                ports.append(parts[0])
            continue

        # Concise OS detection: keep the first match found
        if os_guess is None and line.startswith("Running:"):
            os_guess = line.split(":", 1)[1].strip()
            continue

        if os_guess is None and line.startswith("OS details:"):
            os_guess = line.split(":", 1)[1].strip()
            continue

        if os_guess is None and line.startswith("Aggressive OS guesses:"):
            guess = line.split(":", 1)[1].strip().split(",")[0].strip()
            if guess:
                os_guess = guess
            continue

    return {"os": os_guess or "unknown", "ports": ports, "services": services}
