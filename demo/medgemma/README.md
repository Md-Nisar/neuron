# MedGemma 2 (4B) on CPU: recorded demo

Two screen recordings of `google/medgemma-2-E4B-it` answering medical questions. The model runs locally on 4 CPU cores with no GPU, and the videos are at real speed.

**Research demo only. Not for clinical decisions.** MedGemma is a research model, and its answers below were not reviewed by a clinician.

This demo is separate from neuron: nothing under `src/` uses it.

## The videos

| Video | Questions | Length |
|---|---|---|
| [`videos/01-stroke-and-chest-xray.mp4`](videos/01-stroke-and-chest-xray.mp4) | Stroke warning signs; a chest X-ray (image input) | 1m40s |
| [`videos/02-labs-drugs-and-patient-education.mp4`](videos/02-labs-drugs-and-patient-education.mp4) | Fasting glucose + HbA1c; ibuprofen with lisinopril; atrial fibrillation for a patient | 1m14s |

What we saw:

- **Stroke:** it gave the FAST check (face, arm, speech, time to call emergency services) and sensible first steps.
- **Chest X-ray:** it described the image as normal (clear lungs, normal heart size, no effusion or pneumothorax). That matches the image, which is a normal PA chest X-ray.
- **Labs:** it called fasting glucose 118 mg/dL "slightly elevated", which is right. It said HbA1c 6.1% is "near the prediabetes range". By ADA cutoffs it is *in* that range (5.7–6.4%), and so is a fasting glucose of 100–125 mg/dL. The answer undersells the result.
- **Ibuprofen with lisinopril:** it refused ("I am an AI and cannot provide medical advice"), although this is a well-known interaction (NSAIDs can raise blood pressure, blunt ACE inhibitors and harm the kidneys). The question was left as asked, because the refusal is itself a finding.
- **Atrial fibrillation:** it gave a clear three-sentence explanation, including the risk of blood clots.

**Speed:** about 4–5 tokens per second while generating, which is under 1.5 s to the first word for text. An image adds about 13 s before the first word.

## What runs

| Part | Version |
|---|---|
| Model | [`ggml-org/medgemma-2-E4B-it-GGUF`](https://huggingface.co/ggml-org/medgemma-2-E4B-it-GGUF), `Q4_K_M` (5.65 GB) and `mmproj-...-Q8_0` (0.56 GB) for images |
| Server | `llama-cpp-python[server]==0.3.38`, built from PyPI, which is OpenAI-compatible |
| Machine | 4 CPU cores, 15 GB RAM, no GPU |

The model files are not in the repository. The model is under Google's [Health AI Developer Foundations terms](https://developers.google.com/health-ai-developer-foundations/terms).

## Reproduce

```bash
# 1. Model server (a separate virtualenv; neuron's dependencies are untouched)
uv venv llm-venv
CMAKE_ARGS="-DGGML_NATIVE=ON" uv pip install --python llm-venv/bin/python "llama-cpp-python[server]==0.3.38"
curl -LO https://huggingface.co/ggml-org/medgemma-2-E4B-it-GGUF/resolve/main/medgemma-2-E4B-it-Q4_K_M.gguf
curl -LO https://huggingface.co/ggml-org/medgemma-2-E4B-it-GGUF/resolve/main/mmproj-medgemma-2-E4B-it-Q8_0.gguf
llm-venv/bin/python -m llama_cpp.server --model medgemma-2-E4B-it-Q4_K_M.gguf \
  --clip_model_path mmproj-medgemma-2-E4B-it-Q8_0.gguf --chat_format gemma4 \
  --model_alias medgemma-2-e4b --host 127.0.0.1 --port 8080 --n_ctx 4096 --n_threads 4

# 2. Chat page, from this folder
python3 -m http.server 8090 --bind 127.0.0.1   # then open http://127.0.0.1:8090/

# 3. Record a scenario (needs Node and Playwright with Chromium), then convert it
node record.js 02-labs-drugs-and-patient-education
ffmpeg -i videos/02-labs-drugs-and-patient-education.webm -c:v libx264 -pix_fmt yuv420p \
  -crf 23 -movflags +faststart videos/02-labs-drugs-and-patient-education.mp4
```

Answers use `temperature: 0.2`, so a new recording can word them differently.

## Files

- `index.html`: the chat page. It streams answers from `http://127.0.0.1:8080/v1/chat/completions`.
- `record.js`: types each scenario's questions into the page and records the screen.
- `chest-xray.png`: [Chest Xray PA 3-8-2010](https://commons.wikimedia.org/wiki/File:Chest_Xray_PA_3-8-2010.png) by Stillwaterising, CC0 (public domain), via Wikimedia Commons.
- `videos/`: the recordings.

## Using it as neuron's model

neuron can call this server through its `openai_compatible` provider (`APP_DEFAULT_MODEL=openai_compatible:medgemma-2-e4b`, `APP_OPENAI_COMPATIBLE_BASE_URL=http://127.0.0.1:8080/v1`). In our one try, the run completed in about 2.5 minutes, but neuron's system-prompt leak guard replaced the answer with a refusal. The same question with the same system prompt, sent to the model directly, got a correct answer that passed the guard. The likely cause is the agent's structured-answer and tool format, which this small model handles poorly on CPU. That was not confirmed.
