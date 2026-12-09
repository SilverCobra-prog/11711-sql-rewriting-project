"""Bound Transformers rollout memory without changing GRPO group/update sizes."""


def install_serial_transformers_generation(trainer_class):
    if getattr(trainer_class, '_serial_transformers_generation', False):
        return
    original = trainer_class._generate_single_turn

    def generate(self, prompt_ids, images, multimodal_fields, num_generations, has_tool_images=False):
        if self.use_vllm or len(prompt_ids) <= 1:
            return original(self, prompt_ids, images, multimodal_fields, num_generations, has_tool_images)
        if images is not None or multimodal_fields or has_tool_images:
            raise ValueError('Serial SQL rollout generation expects text-only inputs')
        completions = []
        for prompt in prompt_ids:
            ids, logprobs, mask = original(self, [prompt], None, {}, num_generations, False)
            if logprobs is not None or mask is not None:
                raise ValueError('Unexpected Transformers rollout return format')
            completions.extend(ids)
        return completions, None, None

    trainer_class._generate_single_turn = generate
    trainer_class._serial_transformers_generation = True
