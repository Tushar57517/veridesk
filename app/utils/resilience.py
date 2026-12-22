import pybreaker

pricing_breaker = pybreaker.CircuitBreaker(fail_max=2, reset_timeout=30, name="pricing_mcp")
crm_breaker = pybreaker.CircuitBreaker(fail_max=2, reset_timeout=30, name="crm_mcp")
ticketing_breaker = pybreaker.CircuitBreaker(fail_max=3, reset_timeout=20, name="ticketing_mcp")