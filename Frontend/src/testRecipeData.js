// Temporary frontend fixture for the /test-add-meal chat command.
// Its shape documents the JSON contract expected from POST /api/ask.
export const TEST_RECIPE_RESPONSE = {
  answer: 'Here is a high-protein dinner you can add to today\'s meal log.',
  recipes: [
    {
      id: 9001,
      title: 'Lemon Herb Chicken Bowl',
      description: 'Grilled lemon chicken with brown rice and roasted vegetables.',
      calories: 545,
      protein: 48,
      servings: 1,
      category: 'Dinner',
      ingredients: [
        '8 oz chicken breast',
        '1 cup brown rice',
        '1 cup roasted vegetables',
      ],
      directions: [
        'Season and grill the chicken.',
        'Serve over brown rice with roasted vegetables.',
      ],
    },
  ],
  sources: [],
}
