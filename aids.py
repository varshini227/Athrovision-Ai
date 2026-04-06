from openai import OpenAI

client = OpenAI(
  base_url="https://openrouter.ai/api/v1",
  api_key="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",
)

# Test Claude-3.5-Sonnet for medical analysis
completion = client.chat.completions.create(
  extra_headers={
    "HTTP-Referer": "http://localhost:8000", # Optional. Site URL for rankings on openrouter.ai.
    "X-OpenRouter-Title": "AI Arthroscopy Analyzer", # Optional. Site title for rankings on openrouter.ai.
  },
  model="qwen/qwen3.6-plus:free",  # Free model for testing
  messages=[
    {
      "role": "user",
      "content": """You are an expert Orthopedic Surgeon. Analyze this arthroscopy scenario and provide a structured JSON response:

Scenario: ACL reconstruction surgery with graft tensioning.

Required JSON format:
{
  "overview": "brief summary",
  "diagnosis": "what was found",
  "technique": "surgical approach used",
  "instruments": ["list", "of", "tools"],
  "complications": "any risks noted"
}

Return only valid JSON."""
    }
  ]
)

print("Claude-3.5-Sonnet Response:")
print(completion.choices[0].message.content)

print(completion.choices[0].message.content)