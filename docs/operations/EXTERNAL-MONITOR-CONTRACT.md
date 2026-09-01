# External Monitor Contract

**Endpoint:** `http://<host-ip>:8080/health`  
**Protocol:** HTTP/1.1  
**Method:** GET  
**Authentication:** Network isolation / Firewall allowlist (binds to `127.0.0.1` inside the Bale bot container; exposed via reverse proxy or private VPN if probed from external host)
**Runtime:** Bale bot health endpoint served by `docker-run-bale.sh`; the admin destination is configured at runtime and is never copied into this contract.
**API terminology:** The health check and alerting integration use Bale Bot API resources; no retired transport or destination is part of this contract.

---

## 1. Response Semantics & Payload Rules

- **HTTP 200 (Healthy):**
  Returned when all the following conditions are met:
  1. Internal heartbeat collector has received a recent Bale update or Bale Bot API call within the last 180 seconds.
  2. Database readiness probe (`SELECT 1`) is actively passing.
  3. No unhandled critical runtime exceptions.

- **HTTP 503 (Degraded / Service Unavailable):**
  Returned when:
  1. Database probe has failed or timed out.
  2. No heartbeat activity received within 180 seconds during active polling.
  3. Internal bot components are restarting or uninitialized.

- **Privacy & PII Rules:**
  - Zero customer data, user IDs, usernames, phone numbers, or addresses.
  - Zero payment receipt IDs or transaction amounts.
  - Zero Bale bot tokens, database passwords, or DSNs.
  - Zero traceback strings or internal file paths.

---

## 2. External Monitor Setup Guide (Uptime Kuma / StatusCake)

Because in-host watchdogs cannot detect full host down, kernel lockups, or upstream network partition, an independent external monitor must be configured.

### Recommended Configuration (Uptime Kuma Example):
1. **Monitor Type:** HTTP(s) Keyword / Status Code.
2. **Target URL:** `http://<bot-private-ip-or-proxy>:8080/health` (or private tunnel endpoint).
3. **Heartbeat Interval:** 60 seconds.
4. **Retry Interval:** 20 seconds.
5. **Retries:** 3 consecutive failures before alerting.
6. **Accepted Status Codes:** `200`.
7. **Alert Destinations:** The configured Bale admin runtime destination or an approved email channel; admin IDs and tokens remain runtime-only.

---

## 3. Subsystem Status & Next Actions

- **Current Status:** `EXTERNAL_MONITOR_PENDING`
- **Next Action:** Operator provisions an external Uptime Kuma or external HTTP probe pointing to the health endpoint over a secured network channel.
