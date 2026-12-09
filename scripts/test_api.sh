#!/usr/bin/env bash
# Dùng: BASE=https://ai-sv.nhandh.com API_KEY=xxx ./scripts/test_api.sh
BASE=${BASE:-http://localhost:8000}
API_KEY=${API_KEY:-$(grep -s '^API_KEY=' "$(dirname "$0")/../.env" | cut -d= -f2)}
pass=0; fail=0

# check <tên> <mã http mong đợi> <chuỗi phải có trong body> <body json> [bỏ key=nokey]
check() {
  local name=$1 code=$2 want=$3 body=$4
  [ "$5" != nokey ] && body=$(printf '%s' "$body" | sed "s/}\$/,\"api_key\":\"$API_KEY\"}/")
  out=$(curl -s -m 120 -w '\n%{http_code}' -X POST "$BASE/translate" -H 'content-type: application/json' -d "$body")
  got=${out##*$'\n'}; resp=${out%$'\n'*}
  if [ "$got" = "$code" ] && [[ "$resp" == *"$want"* ]]; then pass=$((pass+1)); echo "PASS  $name -> $resp"
  else fail=$((fail+1)); echo "FAIL  $name (http $got, cần $code) -> $resp"; fi
}

echo "== $BASE"
curl -sf "$BASE/health" >/dev/null && echo "PASS  health" || { echo "FAIL  health (API chưa sẵn sàng)"; exit 1; }
check "en->vi"            200 translatedText '{"q":"hi","source":"en","target":"vi","format":"text","alternatives":3}'
check "ja->en"            200 translatedText '{"q":"今日はいい天気ですね","source":"ja","target":"en","format":"text"}'
check "vi->ja"            200 translatedText '{"q":"Cảm ơn bạn","source":"vi","target":"ja","format":"text"}'
check "q là mảng"         200 '"translatedText":[' '{"q":["hello","thanks"],"source":"en","target":"vi"}'
check "ngôn ngữ lạ"       400 error '{"q":"hi","source":"en","target":"fr"}'
check "source = target"   400 error '{"q":"hi","source":"en","target":"en"}'
check "q rỗng"            400 error '{"q":"","source":"en","target":"vi"}'
check "thiếu api_key"     403 'Invalid API key' '{"q":"hi","source":"en","target":"vi"}' nokey
echo "== $pass pass, $fail fail"; [ $fail -eq 0 ]
