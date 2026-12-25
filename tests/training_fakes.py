"""A character-level tokenizer with the parts of the Qwen3.5 chat template that training uses."""

END = "<|im_end|>"


class FakeTokenizer:
    eos_token = END
    eos_token_id = 1

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        assert not tokenize and add_generation_prompt and not enable_thinking
        turns = "".join(f"<{m['role']}>{m['content']}{END}\n" for m in messages)
        return turns + "<assistant><think>\n\n</think>\n\n"

    def __call__(self, text, *, add_special_tokens):
        assert not add_special_tokens
        return {"input_ids": [ord(c) + 2 for c in text]}

    def decode(self, ids, *, skip_special_tokens):
        assert not skip_special_tokens
        return "".join(END if i == self.eos_token_id else chr(i - 2) for i in ids)
