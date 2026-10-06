"""Demo: ask Gemini three questions about two passages typed in below.

Not a test, so pytest skips it. Uses 3 Gemini requests per run.
Run from Backend/:  python -m tests.demo_generator
"""

from app.rag import get_generator

CHUNKS = [
    "Chicken breast, roasted, skinless: 165 calories and 31 g protein per 100 g.",
    "Atlantic salmon, cooked: 206 calories, 22 g protein and 12 g fat per 100 g.",
]

QUESTIONS = [
    "How much protein is in chicken breast?",       # answered by [1]
    "Which is higher in fat, chicken or salmon?",   # needs both passages
    "How long should I bake a potato?",             # not covered: should decline
]


def main() -> None:
    generator = get_generator()
    print("Model:", generator.model_name, "\n")

    print("Passages given to Gemini:")
    for i, chunk in enumerate(CHUNKS, start=1):
        print(f"  [{i}] {chunk}")
    print()

    for question in QUESTIONS:
        print("Q:", question)
        print("A:", generator.generate(question, CHUNKS))
        print()


if __name__ == "__main__":
    main()
