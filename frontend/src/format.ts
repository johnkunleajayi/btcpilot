const money = new Intl.NumberFormat('en-NG', { style: 'currency', currency: 'NGN' })
export const format = (value: string | null) => value === null ? '—' : money.format(Number(value))
