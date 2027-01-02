<!-- Copyright (c) 2026 CodeFalcon | SPDX-License-Identifier: MIT -->
<div align="center">

<img src="falcon_gateway/static/codefalcon.png" width="68" alt="CodeFalcon">

# FalconLink-Gateway

**CODEFALCON SIGNATURE**  ·  Local block templates  /  Encrypted pool link  /  Live miner dashboard

[![License: MIT](https://img.shields.io/badge/license-MIT-49edce?style=flat-square)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-51dcff?style=flat-square)
[![Version](https://img.shields.io/github/v/tag/codefalcon-dev/falconlink-gateway?sort=semver&label=version&style=flat-square&color=55e8ff)](https://github.com/codefalcon-dev/falconlink-gateway/tags)

[**CodeFalcon Pool**](https://pool.codefalcon.dev/?coin=xbt) · [Quick start](#quick-start) · [BLAKE2b coins](#blake2b-coins) · [Dashboard](#dashboard) · [Troubleshooting](#troubleshooting)

</div>

FalconLink-Gateway connects **BLAKE2b** miners on **XBT, XBTC and ESF**, **SHA3-256T** miners on **FJAR** and **BC3Hash** miners on **BC3** to CodeFalcon Pool. Your node chooses transactions. FalconLink-Gateway adds the pool’s payout instructions, checks the candidate with your node and sends work to miners on your LAN. Your ASIC talks to the gateway, not to the public pool port.

![FalconLink-Gateway v0.19.1 showing FalconLink SOLO with merged ESF payouts](docs/dashboard-v0.19.1.png)

*FalconLink-Gateway v0.19.1 · SOLO pays the finder directly on each chain. The payout mode appears beside the chain name. The screenshot uses documentation-only addresses. Node versions appear below the selected chain. The footer shows the gateway version, not the node version. Simulated XBT + ESF session, not a payment.*

The dashboard reads each configured node’s software identifier from `getnetworkinfo` in the background. It refreshes every five minutes and retries unavailable nodes after one minute. This read is optional: a restricted RPC account can keep mining without it. **Block version** under the current job is a header field, not a software release.
<details><summary>Settings · BitcoinIII and automatic port selection</summary>

![FalconLink-Gateway v0.19.1 settings showing SOLO and merged mining](docs/settings-v0.19.1.png)

FalconLink-Gateway v0.19.1 · XBT with SOLO selected and ESF merged mining. Example settings only.
</details>


## Decentralized mining · Choose your payout

Your node selects transactions. The gateway builds the block and the pool verifies work and calculates payouts. In **Settings → Primary payout**, choose **SOLO**, **TIDES** (default, rolling 8 × difficulty) or **SURGE** for XBT, XBTC, ESF, FJAR or BC3. The gateway selects the dedicated TCP port automatically and keeps the same public key.

| Primary | FalconLink SOLO | FalconLink TIDES | FalconLink SURGE |
| --- | ---: | ---: | ---: |
| FJAR | 28936 | 28916 | 28926 |
| BC3 | 28939 | 28919 | 28929 |
| XBT | 28935 | 28915 | 28925 |
| XBTC | 28937 | 28917 | 28927 |
| ESF | 28938 | 28918 | 28928 |

**SOLO requires FalconLink-Gateway v0.19.0 or newer.** The finder receives the entire block value including transaction fees, less the 1% pool fee rounded down to the smallest unit. No shared window, reserve or round is used. SOLO on XBT or XBTC with merged ESF selects SOLO for ESF as well. Each chain pays its own finder address only if it finds a block. These listeners are separate from Stratum SOLO. Both connections require explicit confirmation; unavailable ESF work does not change the primary payout plan.

Use v0.12.0 or newer for merged SURGE. A saved v0.10.0 SURGE preset moves to the matching port on startup. Your ASIC still connects to the same local miner port. SURGE requires explicit pool confirmation; the gateway will not fall back to TIDES.

Each coin has its own FalconLink SURGE round, separate from Stratum. The finder gets 45%, the next two eligible wallets by work get 20% and 12%, and 22% is shared by work. Ties split prizes and unused prizes return to the shared portion. The fee is 1%. With no prior work, the finder receives 99%. Merged ESF follows the primary plan starting with v0.12.0. Each chain pays independently. Earlier gateways use TIDES for merged ESF.

## Quick start

Install **Python 3.11 or newer** and sync the node for your chain. For XBT, use a Bitcoin Knots node following the BLAKE2b fork.

```sh
git clone https://github.com/codefalcon-dev/falconlink-gateway.git
cd falconlink-gateway
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/falconlink
```

<details>
<summary>Windows · PowerShell</summary>

```powershell
git clone https://github.com/codefalcon-dev/falconlink-gateway.git
Set-Location falconlink-gateway
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\falconlink.exe
```
</details>

1. Open [**Settings**](http://127.0.0.1:7152/) in the top bar beside the connection status on the gateway computer. The browser opens automatically on first launch unless you pass `--no-browser`.
2. Select **XBT, XBTC, ESF, FJAR or BC3**. Enter a public payout address for that chain and your node’s RPC URL, username and password. Never enter a wallet seed or private key.
3. For a separate ASIC, set **Gateway LAN IP** to the gateway computer’s private IPv4 address. Select **Save & connect**. Wait for **Online** and a block height.
4. Configure the miner using the example below. Replace the IP and wallet; use a different worker name on each device.

| Miner field | Example |
|:--|:--|
| URL | `stratum+tcp://192.168.1.20:3333` |
| Username | `YOUR_XBT_ADDRESS.rig01` |
| Password | `x` |

**Your public IP address** is the address ipify sees for the gateway, not the computer viewing the dashboard. Opening the dashboard starts a background HTTPS lookup at api.ipify.org (IPv6 fallback: api6.ipify.org), cached for ten minutes. No wallet, miner, node or pool details are sent. Click the address to copy it. A VPN or carrier NAT may prevent inbound connections even when the address is correct. Use the Stratum URL on your LAN.

### Optional ZMQ block notifications

Under **Settings**, enter the node’s **ZMQ hashblock port**. The gateway uses the host from that node’s RPC URL. Merged ESF has its own optional port on the ESF RPC host. Use a private interface and the node’s `zmqpubhashblock` publisher, not a transaction or raw block stream. Leave the field blank for RPC only.

**Connected** confirms the ZMQ handshake. **Last signal** appears after the first hashblock message. A notification triggers an earlier RPC check; it never supplies trusted block data. RPC polling continues even when ZMQ is connected, and the gateway reconnects automatically if the feed drops.

## GPU miner integration · BitcoinIII and FJARCODE

Choose **BC3** or **FJAR** in Settings. Use a synced mainnet node for that coin, your own receive address and **SOLO**, **TIDES** or **SURGE**. Connect an SV1 miner to **your gateway** at `stratum+tcp://GATEWAY_LAN_IP:3333`, not the encrypted pool port. Use the configured payout address followed by `.worker01` and password `x`. Neither coin supports ESF merged mining or legacy DATUM here.

| Coin | Miner algorithm | Local initial / min | Gateway → SOLO / TIDES / SURGE |
| --- | --- | --- | --- |
| BitcoinIII (BC3) | `bc3hash` | 0.0008 / 0.0001 | 28939 / 28919 / 28929 |
| FJARCODE (FJAR) | `sha3-256t` | 1 / 0.0001 | 28936 / 28916 / 28926 |

**Read-only discovery:** [miner-profiles.json](docs/miner-profiles.json) describes both profiles. A running gateway exposes the same schema plus `active` at `GET http://127.0.0.1:7152/miner.json` (use your dashboard port), also under `miner_info` in /stats.json. Use the active miner port and verify the ticker, algorithm and readiness before connecting. Miner discovery omits wallet and RPC credentials. Keep the dashboard private. This is an integration interface, not automatic configuration of any miner.

### BC3Hash library · Linux x86-64

BC3 additionally needs the upstream BitcoinIII library. Activate your FalconLink virtual environment and install BitcoinIII Core build prerequisites including CMake and a C++20 compiler. From the gateway source checkout:

```sh
git clone https://gitlab.com/bitcoiniii/bitcoiniii-core.git ../bitcoinIII-core
git -C ../bitcoinIII-core checkout --detach 9fe5664d28f37bcd37cc20883f78e85b0255269e
native/build-bc3.sh ../bitcoinIII-core
```

The script builds the pinned upstream sources with the [C ABI wrapper](native/bridge.cpp) and verifies a known mainnet-compatible vector before installing into the virtual environment. See [BitcoinIII license](native/COPYING) and [secp256k1 license](native/COPYING.secp256k1). For a custom installation set `FALCONLINK_BC3_LIBRARY` to an absolute path. BC3 refuses to run without a matching library. BC3 pool-link work is counted in 0.0001 units, independent of the public Stratum display scale.

## FJAR · SHA3-256T

Use a synced FJARCODE node (pruning is supported). Select **FJAR** and enter your **CashAddr or CodeQuantum** payout address. Use that exact address as your Stratum V1 username, optionally followed by `.worker01`. Connect a SHA3-256T miner to the gateway, not the pool. Initial difficulty defaults to 1 (approximately 4.295 billion hashes per share on average). ESF merged mining and DATUM are not available on this route.

## BLAKE2b coins

Use a BLAKE2b miner that supports Siacoin Stratum with v2 headers. Point the miner at your local gateway. The gateway connects to the pool endpoint for your selected coin.

| Coin | Network | FalconLink endpoint |
|:--|:--|:--|
| **XBT** | Bitcoin Knots | `falconlink.codefalcon.dev:28915` |
| **XBTC** | Bitcoin Knots Cash | `falconlink.codefalcon.dev:28917` |
| **ESF** | ElevenSeventyFive | `falconlink.codefalcon.dev:28918` |

**One payout address per coin per gateway.** Multiple miners can connect simultaneously with the same address and distinct worker names (for example, `ADDRESS.rig01` and `ADDRESS.rig02`). Other wallet addresses are rejected. The separate ESF address is configured only in Settings. This is not access control: keep the miner port on a trusted network.

Each coin has its own port and pinned public key. Switching coins loads the matching pool preset and clears the payout address. Enter an address for the new coin before reconnecting. The gateway does not fall back to solo mining.

## XBT or XBTC + ESF merged mining

**Merged mining requires a synced ESF node.** This extension is not part of DATUM v1.
Upgrading from 0.8.x? Until you enter ESF RPC settings, your primary chain continues alone.

1. Sync your primary node and a separate ElevenSeventyFive mainnet node. No ESF wallet is needed on the node.
2. In **Settings**, select **XBT** or **XBTC** and configure your primary node and payout address.
3. Enable **Merge mine ESF**, enter your ESF payout address and the separate ESF RPC URL, username and password. Choose **Save & connect**. Keep both RPC endpoints private.
4. Leave your ASIC on the gateway with its primary-chain username. Check **Pool link** for the local ESF height and accepted shares.

The ESF node needs `getblockhash`, `getbestblockhash`, `getblocktemplate` (including proposal mode) and `submitblock`.
With `aux2`, your node selects the ESF transactions. The gateway sends the template to the pool for independent validation and the selected payout split. Both sides reconstruct the child and compare commitments before mining. Both submit winning blocks independently. The gateway never falls back to a pool-selected ESF template. Allow outbound TCP for your primary mode (table above), plus 28918 for ESF TIDES, 28928 for ESF SURGE or 28938 for ESF SOLO. If the ESF server does not confirm the requested plan, primary mining continues without ESF.

Standard DATUM and FalconLink share the XBT port and key. DATUM uses the same rolling window as FalconLink TIDES.
Enabling ESF does not change the primary port or split the primary rewards.
Only participating gateways submit work to the ESF window. The retired pinned XBT
merged preset upgrades automatically at startup. Check **Pool link → Merged mining** for the child height and
share counts. **Active** means the current primary job includes live ESF work.
**Waiting** means ESF is enabled but no matching job is ready. **Off** means ESF is disabled. If ESF is unavailable, the primary continues alone. Each chain uses its own
payout plan, block reward and 1% fee. The dashboard payout list covers the
primary job; check the ESF FalconLink pool view for ESF payouts.

## Dashboard

| Panel | What to look for |
|:--|:--|
| **Miner setup** | Copy the Stratum URL and worker login into your miner. A loopback address only works on the gateway computer. |
| **Pool link** | Authenticated connection status, upstream host, received coinbase tag and difficulty. BLAKE2b initial and minimum difficulty default to 2,048. Initial and minimum are separate settings. The pool minimum governs upstream credit, not the local start value. |
| **Hashrate** | Estimated from accepted work over the last 10 minutes, or since startup for a new session. Each miner uses its own connection time. Recent work from disconnected clients still counts toward the gateway total until it expires. |
| **Miners** | One row per miner connection, including those waiting for authorization. Check worker, current difficulty, agent, local IP, uptime, accepted and rejected shares, and last submission. |
| **Block payouts** | The active job’s copyable payout addresses, amounts and percentages. If the node cannot resolve a unique address, the raw output script is shown. The 1% fee is labeled **Pool fee**. Other amounts are labeled **Pool output** because they may include more than the fee. |
| **Settings** | Node, payout address, miner listener and pool key. Saving reconnects local miners. An unchanged RPC login can keep its stored password. |

**VarDiff** adjusts each miner independently, including FJAR, targeting roughly one accepted share every 10 seconds. It steps up or down by a factor of two on new jobs. Earlier jobs keep their original difficulty while valid. The gateway counts local rejects separately from pool rejects. CodeFalcon’s XBTC and ESF dashboards show pool rejects over 24 hours, not the gateway session total.

**Initial and minimum difficulty** accept values from 0.0001 to 2^52 with up to four fractional digits. Set the minimum no higher than the initial value. FJAR starts at 1 with a default local minimum of 0.0001. Use password `x` for VarDiff or `d=8` for fixed difficulty 8. An explicit `d=` overrides both local defaults. Network and auxiliary block targets still take priority so winning work is not skipped.

**Local vs. pool work.** The encrypted pool protocol commits an integer power of two in the job. For a lower or intermediate local difficulty, the upstream target is the next supported power of two at or above the pool minimum. Only qualifying shares go to the pool. Easier shares are acknowledged locally and help estimate hashrate but earn no pool credit. Hover over the client row to see upstream difficulty. Very low settings can overload a fast miner or gateway.

**Restart** (beside Settings) asks for confirmation and your settings password if configured. It restarts the mining connections and resets session counters without changing saved settings or the pool’s work ledger. The dashboard stays open.

**Secondary / Miner Tag** defaults to `FalconLink`. Set up to 32 printable ASCII characters or clear it in Settings. This tag is public in a mined block’s coinbase; do not put private information there. It does not replace the pool tag.

For CodeFalcon’s pinned endpoints (including private RFC 1918 IPv4 addresses with the same coin-specific port and public key) the gateway separately reports a receipt for an accepted share, a random session identifier, the worker name, miner agent, session rejection count, difficulty mode (never the miner password), public secondary tag and gateway version to the pool over HTTPS. Use a public worker name. Reports never change credits or payouts and are not required for mining. Other gateways can continue using the XBT DATUM connection without reporting.

**A share is not a balance.** XBT TIDES uses an 8× difficulty rolling work window and a 1% pool fee. A payout requires an accepted block. See the [pool guide](https://pool.codefalcon.dev/guide/?coin=xbt) for output limits and settlement details.

### Remote miners

**Online** describes the upstream pool link, not external reachability. Check **Miner setup** separately. If it says **Local only**, set Gateway LAN IP to the gateway computer’s private IP, not the router’s public address. Test on the LAN first. The latest connection event distinguishes TCP, subscribe and authorization. Use the displayed wallet and a worker suffix.

For a remote service, restrict inbound access to trusted sources. If using NAT, the external TCP port must forward to the displayed LAN IP and local Stratum port. Never expose the dashboard or node RPC. The miner password `x` is not access control. The public FalconLink upstream port is not a Stratum endpoint.

### Optional settings password

There is no password by default. Set one under **Settings → Settings access** to lock both reading and saving settings. Reopen Settings with the current password to change or remove it. This does not hide dashboard statistics or payout addresses and is separate from the miner and RPC passwords.

### Network boundaries

| Direction | TCP | Access |
|:--|:--|:--|
| Browser → gateway | 7152 | Loopback only |
| ASIC → gateway | 3333 | Trusted LAN only |
| Gateway → node | Your RPC port | Private network only |
| Gateway → BC3 · SOLO / TIDES / SURGE | 28939 / 28919 / 28929 | Outbound, encrypted |
| Gateway → FJAR · SOLO / TIDES / SURGE | 28936 / 28916 / 28926 | Outbound, encrypted |
| Gateway → XBT / XBTC / ESF · SOLO | 28935 / 28937 / 28938 | Outbound, encrypted |
| Gateway → XBT / XBTC / ESF · TIDES | 28915 / 28917 / 28918 | Outbound, encrypted |
| Gateway → XBT / XBTC / ESF · SURGE | 28925 / 28927 / 28928 | Outbound, encrypted |

Keep the dashboard and RPC private. Do not expose Stratum to unrestricted internet traffic. Settings are stored locally under `~/.falconlink/`; protect the machine and account. The RPC password is not returned by the settings API.

## Winning-block recovery

The gateway writes winning submissions (not ordinary shares) to a private SQLite
outbox alongside its configuration before submitting them. Keep that directory
writable and persistent. The outbox contains block and worker data, not RPC
credentials. Restarting with the same coin, wallet and pool key resumes retries.
Failures back off up to five minutes. Do not delete the database during upgrades.

When both ends negotiate `replay1`, BC3, FJAR, primary XBT merged, XBTC and standalone ESF can recover a winning submission
after reconnecting. The pool checks the original signed allocation and canonical
block header before acknowledging the exact proof. Duplicate delivery does not
earn duplicate credit. Standard DATUM sessions use no new messages.
With `auxreplay1`, the gateway also saves ESF merged winners before broadcasting.
It retries after reconnects and restarts with the same parent, payout mode,
ESF wallet and pool key. The pool retains assignments for 4,320 ESF blocks
and checks the canonical block before restoring missing credit. A matching
acknowledgement clears the pending winner. Ordinary shares are not replayed.
On standard XBT the
gateway retries local broadcast and checks the CodeFalcon block listing; that
confirms visibility, not a retroactive share credit. No queue guarantees a block
will win a chain race.

## Troubleshooting

- **Waiting for work:** verify node sync, the selected chain, pool address and key. XBT must advertise the BLAKE2b rule.
- **No miners:** use the gateway computer’s IP instead of localhost on external ASICs. Check the LAN firewall.
- **Miner disconnects:** use the configured wallet followed by a dot and a simple worker name. Check that the miner supports Siacoin Stratum with v2 headers.
- **No shares yet:** connecting and receiving work do not count as an accepted share. Check job difficulty and the worker row.

## Development

Run `.venv/bin/python -m unittest` from the checkout for offline tests. Use `.venv/bin/falconlink --version` to check the installed version. Gateway tags are separate from pool website versions.

## License and compatibility

Original FalconLink-Gateway code is under the [MIT License](LICENSE). The XBT client supports DATUM v1. For another implementation of the protocol, see [CONVOY Mining’s DATUM Gateway](https://github.com/CONVOYMining/datum_gateway). FalconLink-Gateway is a separate project and does not bundle that gateway. No third-party endorsement is implied.

Dependencies retain their own licenses. Chakra Petch is distributed under the [SIL Open Font License](falcon_gateway/static/chakra-OFL.txt). CodeFalcon branding and artwork belong to CodeFalcon.
