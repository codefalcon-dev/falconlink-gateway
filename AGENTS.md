# FalconLink-Gateway releases

- For every GUI change, capture the updated dashboard in a browser using non-sensitive example data. Update the screenshot and caption in README.md in the same commit. Use a versioned filename under docs/ and check the layout at desktop and mobile widths.
- Use semantic versions, show the same version in the dashboard and CLI, and publish each release with an annotated vMAJOR.MINOR.PATCH tag. Never move a published tag.
- Run tests locally and push completed changes to origin/main. Do not use GitHub Actions or hosted CI. Keep credentials, keys and local configuration out of Git.
