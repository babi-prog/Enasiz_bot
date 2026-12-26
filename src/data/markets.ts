import type { Market } from '../types/market'

// Illustrative mock forecasts for the educational prototype.
export const MARKETS: Market[] = [
  {
    id: 'weather-addis-rain-apr-2027',
    category: 'weather',
    question: {
      en: 'Will Addis Ababa get rain in the first week of April 2027?',
      am: 'በኤፕሪል 2027 የመጀመሪያ ሳምንት አዲስ አበባ ዝናብ ታገኛለች?',
    },
    source: 'National Meteorology (mock)',
    resolves_on: '2027-04-08',
    volume_points: 128400,
    yes_price_mu: 620,
    featured: true,
    mm_quoting: true,
    book: {
      bids: [
        { price_mu: 610, shares: 2400 },
        { price_mu: 600, shares: 4100 },
        { price_mu: 590, shares: 6200 },
      ],
      asks: [
        { price_mu: 630, shares: 2200 },
        { price_mu: 640, shares: 3900 },
        { price_mu: 650, shares: 5800 },
      ],
    },
  },
  {
    id: 'sports-boston-marathon-2027',
    category: 'sports',
    question: {
      en: 'Will an Ethiopian athlete win a 2027 Boston Marathon title?',
      am: 'በ2027 የቦስተን ማራቶን ኢትዮጵያዊ አትሌት ያሸንፋል?',
    },
    source: 'Race results (mock)',
    resolves_on: '2027-04-20',
    volume_points: 86450,
    yes_price_mu: 470,
    featured: false,
    mm_quoting: true,
    book: {
      bids: [
        { price_mu: 460, shares: 3200 },
        { price_mu: 450, shares: 5100 },
        { price_mu: 440, shares: 7300 },
      ],
      asks: [
        { price_mu: 480, shares: 2800 },
        { price_mu: 490, shares: 4700 },
        { price_mu: 500, shares: 6400 },
      ],
    },
  },
  {
    id: 'exams-grade-12-pass-2027',
    category: 'exams',
    question: {
      en: 'Will the 2027 Grade 12 national exam pass rate exceed 10%?',
      am: 'የ2027 የ12ኛ ክፍል ብሔራዊ ፈተና የማለፍ ምጣኔ ከ10% ይበልጣል?',
    },
    source: 'Education Ministry (mock)',
    resolves_on: '2027-10-30',
    volume_points: 54200,
    yes_price_mu: 380,
    featured: false,
    mm_quoting: true,
    book: {
      bids: [
        { price_mu: 370, shares: 1900 },
        { price_mu: 360, shares: 3500 },
        { price_mu: 350, shares: 5200 },
      ],
      asks: [
        { price_mu: 390, shares: 2100 },
        { price_mu: 400, shares: 3800 },
        { price_mu: 410, shares: 5600 },
      ],
    },
  },
  {
    id: 'tech-foldable-phone-2027',
    category: 'tech',
    question: {
      en: 'Will a major phone maker announce a new foldable before July 2027?',
      am: 'ከጁላይ 2027 በፊት አንድ ትልቅ ስልክ አምራች አዲስ ታጣፊ ስልክ ያስተዋውቃል?',
    },
    source: 'Company announcements (mock)',
    resolves_on: '2027-07-01',
    volume_points: 214700,
    yes_price_mu: 850,
    featured: false,
    mm_quoting: true,
    book: {
      bids: [
        { price_mu: 840, shares: 2800 },
        { price_mu: 830, shares: 4600 },
        { price_mu: 820, shares: 6900 },
      ],
      asks: [
        { price_mu: 860, shares: 2500 },
        { price_mu: 870, shares: 4300 },
        { price_mu: 880, shares: 6100 },
      ],
    },
  },
  {
    id: 'culture-meskel-demera-2027',
    category: 'culture',
    question: {
      en: 'Will the 2027 Meskel Demera be held at Meskel Square?',
      am: 'የ2027 የመስቀል ደመራ በመስቀል አደባባይ ይከበራል?',
    },
    source: 'City announcements (mock)',
    resolves_on: '2027-09-28',
    volume_points: 98750,
    yes_price_mu: 850,
    featured: false,
    mm_quoting: true,
    book: {
      bids: [
        { price_mu: 840, shares: 1700 },
        { price_mu: 830, shares: 3100 },
        { price_mu: 820, shares: 4800 },
      ],
      asks: [
        { price_mu: 860, shares: 1900 },
        { price_mu: 870, shares: 3300 },
        { price_mu: 880, shares: 5000 },
      ],
    },
  },
  {
    id: 'tech-moon-landing-2027',
    category: 'tech',
    question: {
      en: 'Will people land on the Moon before 31 December 2027?',
      am: 'ከዲሴምበር 31፣ 2027 በፊት ሰዎች ጨረቃ ላይ ያርፋሉ?',
    },
    source: 'Space agency reports (mock)',
    resolves_on: '2027-12-31',
    volume_points: 342800,
    yes_price_mu: 120,
    featured: false,
    mm_quoting: false,
    book: {
      bids: [
        { price_mu: 110, shares: 6400 },
        { price_mu: 100, shares: 9800 },
        { price_mu: 90, shares: 14500 },
      ],
      asks: [
        { price_mu: 130, shares: 5900 },
        { price_mu: 140, shares: 9200 },
        { price_mu: 150, shares: 13800 },
      ],
    },
  },
]
