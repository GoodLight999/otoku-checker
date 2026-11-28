import json

from gemini_config import configured_model, create_client


def check_model_config():
    model = configured_model()
    print(f"Configured Gemini model: {model}", flush=True)
    with create_client() as client:
        response = client.models.generate_content(
            model=model,
            contents='Return this JSON object exactly: {"ok":true}',
            config={"response_mime_type": "application/json", "temperature": 0.0},
        )
        if json.loads(response.text) != {"ok": True}:
            raise RuntimeError("Gemini returned an unexpected health-check response")
    print("Gemini JSON generation passed", flush=True)


if __name__ == "__main__":
    check_model_config()
