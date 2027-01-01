import type { Category } from '../types/market'

export const CATEGORY_OPTIONS: Category[] = [
  'tech',
  'sports',
  'weather',
  'culture',
  'exams',
  'community',
]

const CATEGORY_RULES: ReadonlyArray<readonly [string, Category]> = [
  ['addis ababa get rain', 'weather'],
  ['rain in addis ababa on 3 january', 'weather'],
  ['boston marathon', 'sports'],
  ['grade 12 national exam', 'exams'],
  ['land on the moon', 'tech'],
  ['demo test', 'tech'],
  ['demo group reach 10 forecasters', 'community'],
  ['50 total forecasts', 'community'],
  ['market 1 yes price', 'tech'],
  ['reach 100 forecasters', 'community'],
  ['addis night theme', 'culture'],
  ['user-created markets', 'tech'],
  ['colleague reply this week', 'community'],
  ['opencode quota', 'tech'],
  ['forecast every day this week', 'community'],
  ['run out of points this week', 'community'],
  ['new market be created every day', 'tech'],
  ['first notification this week', 'tech'],
  ['zero downtime days this week', 'tech'],
  ['20 markets be open at once', 'tech'],
  ['group calibration score', 'community'],
  ['5 markets resolve in january', 'community'],
  ['trademark application', 'culture'],
  ['pricing discussion', 'culture'],
  ['first void resolution', 'tech'],
]

export function inferCategory(question: string): Category | null {
  const lowered = question.toLowerCase()
  for (const [needle, category] of CATEGORY_RULES) {
    if (lowered.includes(needle)) return category
  }
  return null
}
