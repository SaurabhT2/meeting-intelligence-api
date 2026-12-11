class NonRetryableJobError(Exception):
    """A known job-input or ownership failure that should not be retried."""
