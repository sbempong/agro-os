// What one wage rate buys. Matches backend/app/services/payroll_calculation.py.
export const PAY_UNITS = {
  hourly: 'per hour',
  daily: 'per day',
  shift: 'per shift',
  monthly: 'per month',
}

export function formatWageRate(rate, payType) {
  return `GHS ${(rate ?? 0).toFixed(2)} ${PAY_UNITS[payType] || ''}`.trim()
}
