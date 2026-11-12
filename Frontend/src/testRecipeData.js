// Temporary frontend fixture for the /test-add-meal chat command.
// Its shape documents the JSON contract expected from POST /api/ask.
// Nutrition values are illustrative test data, not verified measurements.
export const TEST_RECIPE_RESPONSE = {
  answer: 'Here is a meal idea. Review the nutrition values before adding it to today\'s log.',
  recipes: [
    {
      id: 9001,
      title: 'Lemon Herb Chicken Bowl',
      description: 'Grilled lemon chicken with brown rice and roasted vegetables.',
      calories: 545,
      protein: 48,
      carbs: 60,
      fat: 13,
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
    {
      id: 9002,
      title: 'Greek Yogurt Berry Crunch',
      description: 'Greek yogurt with mixed berries, almonds, granola, and honey.',
      calories: 315,
      protein: 24,
      carbs: 35,
      fat: 9,
      servings: 1,
      category: 'Breakfast',
      ingredients: [
        '1 cup Greek yogurt',
        '1 cup mixed berries',
        '1/4 cup granola',
        '2 tbsp almonds',
      ],
      directions: [
        'Add the yogurt and berries to a bowl.',
        'Top with granola, almonds, and honey.',
      ],
    },
    {
      id: 9003,
      title: 'Spicy Chickpea Power Bowl',
      description: 'Roasted chickpeas, quinoa, greens, and creamy tahini dressing.',
      calories: 460,
      protein: 19,
      carbs: 62,
      fat: 15,
      servings: 1,
      category: 'Lunch',
      ingredients: [
        '1 cup roasted chickpeas',
        '3/4 cup cooked quinoa',
        '2 cups mixed greens',
        '2 tbsp tahini dressing',
      ],
      directions: [
        'Place quinoa and greens in a bowl.',
        'Add chickpeas and finish with tahini dressing.',
      ],
    },
  ],
  sources: [],
}
