# Cassie voice for simulation

## On this PC

Close the existing server before launching the voice updater. Paste a replacement Gemini key into the hidden terminal prompt, open http://127.0.0.1:8000/ and refresh. Enable Background voice once and grant microphone access. The choice persists on this browser. Turn it off to stop capture. The tab can be in the background but must stay open. Browser suspension or autoplay restrictions may require a click. Local background mode renews its voice connection without the hourly runtime cap, so provider usage charges can continue. Silence filtering is approximate and nearby speech may reach Gemini even without a wake word. With voice enabled, microphone audio goes to Gemini, along with selected traffic information for warnings and answers. Local tones and the safety engine work without a voice session.

Use the wrong-way preset for a noncritical oncoming warning followed by local emergency tones. Slow or missing model responses are discarded when the remaining warning time is too short. A driver change resets recent warning context. Voice does not operate the vehicle.

## Hosting on a private test server

Use a dedicated host with Python 3.12, Node 20+, Caddy 2.8+ and a DNS name pointing to it. Install requirements.txt in a virtual environment. Use one CAS process. Expose ports 80 and 443 only to intended testers. Keep the CAS listener bound to 127.0.0.1 and keep proxy administration private.

1. Copy app/Caddyfile.txt to a protected directory outside the project. Place drivers.txt beside it. Use caddy hash-password interactively for each tester. Each line of drivers.txt contains a unique username, one space and its password hash. Use letters, digits, dot, dash or underscore for usernames up to 48 characters. Never use plaintext passwords.
2. Set CAS_PUBLIC_ORIGIN in both services to the exact HTTPS origin without a trailing slash. Set CAS_PROXY_TOKEN to the same private random value in both services, generated once with Python secrets.token_urlsafe(32). Set GEMINI_API_KEY only in the CAS service. Use service secrets outside the project. Do not expose 8000 or trust client-supplied proxy headers.
3. From the project run python -m app.main --host 127.0.0.1 --port 8000. From the protected directory run caddy validate --config Caddyfile.txt --adapter caddyfile and then caddy run --config Caddyfile.txt --adapter caddyfile. Caddy handles HTTPS, password checks and WebSocket upgrades.
4. Before inviting testers, verify unauthenticated access gets a password challenge, direct access to port 8000 is blocked externally, and each tester can start their own voice session over HTTPS. Test microphone revocation, failed API requests, disconnects and stale warnings in simulation.

The simulation and its report are shared among trusted testers. Accounts isolate voice sessions and usage, not dashboard administration. For separate simulations deploy separate instances. Each remote account has one session at a time, 15 minutes per session, 30 minutes per rolling hour, six connection attempts and eight warning requests per minute. Eight simultaneous accounts maximum. Each warning can use another brief Gemini Live connection. In-memory limits reset when the process restarts. Set provider quotas separately. This is a simulation, with no guarantees of speech accuracy or latency.
