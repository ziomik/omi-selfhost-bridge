# curl examples

```bash
export BRIDGE=http://127.0.0.1:8000
export TOKEN=<your API_TOKEN>

# Send a conversation exactly like Omi would
curl -X POST "$BRIDGE/omi/conversation?uid=demo&token=$TOKEN" \
     -H 'Content-Type: application/json' -d @examples/conversation.json

# Real-time transcript segments (a bare JSON array, as documented by Omi)
curl -X POST "$BRIDGE/omi/transcript?uid=demo&session_id=s1" \
     -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '[{"text":"Buy milk on the way home.","speaker":"SPEAKER_00","start":0,"end":2}]'

# Read back
curl -H "Authorization: Bearer $TOKEN" "$BRIDGE/api/conversations?q=timeline"
curl -H "Authorization: Bearer $TOKEN" "$BRIDGE/api/conversations/memory_abc123"

# Straight from the database
sqlite3 data/omi_bridge.db "select started_at, title from conversations order by started_at desc limit 10;"
```
