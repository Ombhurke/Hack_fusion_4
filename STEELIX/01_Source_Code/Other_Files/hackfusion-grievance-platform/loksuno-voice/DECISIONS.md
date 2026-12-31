### LokSuno Voice initial outbound test (2026-12-29)

Use the native ElevenLabs Twilio integration with a dedicated test agent. Keep an isolated local FastAPI operator console and separate signed webhook listener. SQLite under the operator profile is a single-machine test ledger only. No access to citizen records, production jobs or WhatsApp. Retain minimal call metadata, no raw audio or transcripts. Require explicit opt-in and one configured destination. Use existing backend dependencies. Shared deployment and Supabase integration require a later decision.
