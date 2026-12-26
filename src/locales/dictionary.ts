const en = {
  tagline: 'Forecasting with play points', balance: 'Balance', points: 'points',
  markets: 'Forecasts', portfolio: 'My forecasts', all: 'All', tech: 'Tech',
  sports: 'Sports', weather: 'Weather', culture: 'Culture', exams: 'Exams',
  featured: 'Featured', yes: 'Yes', no: 'No', chance: 'chance of Yes',
  source: 'Source', resolves: 'Resolves', volume: 'Volume',
  quoting: 'mm_bot is quoting', forecast: 'Forecast', yourForecast: 'Your forecast',
  amount: 'Points to use', used: 'Points used', price: 'Price per share', shares: 'Shares',
  cost: 'Used for shares', remainder: 'Remainder (stays in balance)',
  payout: 'Returned if correct', net: 'Net change if correct',
  confirm: 'Confirm forecast', close: 'Close', insufficient: 'Not enough points',
  tooSmall: 'This amount does not cover one share', invalid: 'Enter a whole number',
  success: 'Forecast recorded', empty: 'No forecasts yet',
  noMarkets: 'No forecasts in this category',
  disclaimer: 'Educational only. Points are free and cannot be bought, redeemed or transferred.',
}
export type DictKey = keyof typeof en
const am: Record<DictKey, string> = {
  tagline: 'በጨዋታ ነጥቦች ትንበያ', balance: 'ቀሪ ነጥብ', points: 'ነጥብ',
  markets: 'ትንበያዎች', portfolio: 'የእኔ ትንበያዎች', all: 'ሁሉም', tech: 'ቴክኖሎጂ',
  sports: 'ስፖርት', weather: 'የአየር ሁኔታ', culture: 'ባህል', exams: 'ፈተናዎች',
  featured: 'ተመራጭ', yes: 'አዎ', no: 'አይ', chance: 'የ«አዎ» ዕድል',
  source: 'ምንጭ', resolves: 'ውጤት የሚታወቅበት', volume: 'እንቅስቃሴ',
  quoting: 'mm_bot ዋጋ እያቀረበ ነው', forecast: 'ይተንብዩ', yourForecast: 'የእርስዎ ትንበያ',
  amount: 'የሚጠቀሙት ነጥብ', used: 'የተጠቀሙት ነጥብ', price: 'የአንድ ድርሻ ዋጋ', shares: 'ድርሻዎች',
  cost: 'ለድርሻ የዋለ', remainder: 'የተረፈ (በቀሪ ነጥብ ይቆያል)',
  payout: 'ትክክል ከሆኑ የሚመለስልዎ', net: 'ትክክል ከሆኑ የተጣራ ለውጥ',
  confirm: 'ትንበያውን ያረጋግጡ', close: 'ዝጋ', insufficient: 'በቂ ነጥብ የለዎትም',
  tooSmall: 'ይህ መጠን ለአንድ ድርሻ አይበቃም', invalid: 'ሙሉ ቁጥር ያስገቡ',
  success: 'ትንበያዎ ተመዝግቧል', empty: 'እስካሁን ምንም ትንበያ የለም',
  noMarkets: 'በዚህ ምድብ ትንበያ የለም',
  disclaimer: 'ለትምህርት ብቻ። ነጥቦቹ ነፃ ናቸው፤ አይገዙም፣ አይመነዘሩም፣ ለሌላ ሰው አይተላለፉም።',
}
export const dictionary = { en, am }
