#!/bin/sh
# Runs once next to the bundled Ollama: registers LLM-jp from the GGUF in /models (no download).
set -e
MODEL="${FUROSHIKI_LLM_MODEL:-llm-jp-4.1-8b}"
FILE="/models/${FUROSHIKI_MODEL_FILE:-llm-jp-4.1-8b-thinking-Q4_K_M.gguf}"
export OLLAMA_HOST=http://llm:11434
until ollama list >/dev/null 2>&1; do sleep 1; done
if ollama list | grep -q "^${MODEL}:"; then
  echo "furoshiki: ${MODEL} is ready"; exit 0
fi
if [ ! -f "$FILE" ]; then
  echo "furoshiki: ${FILE} がありません。models/ に LLM-jp の GGUF を置いてください（README の「同梱の LLM」）" >&2; exit 1
fi
sed "s#^FROM .*#FROM ${FILE}#" /setup/Modelfile > /tmp/Modelfile
ollama create "$MODEL" -f /tmp/Modelfile
echo "furoshiki: ${MODEL} is ready"
