### Connect "sync-files" to a Git repository
<br>

You can synchronize your local folders to any Git server (GitHub, GitLab, Gitea, Bitbucket, or a self-hosted Git repository). With our multi-repository support, you can even sync different folders to entirely different Git repositories or branches!

#### 1. Create your remote Git repositories
- Go to your favorite Git provider (e.g., [GitHub New Repo](https://github.com/new) or GitLab).
- Create a new repository for your backup data (it can be Private or Public).
- **Tip**: Initialize the repository with an initial branch (typically named `main` or `master`), though empty repositories are also supported.

---

#### 2. Choose SSH or HTTPS: the repository URL decides

- A URL starting with `git@…` or `ssh://` uses **SSH**.
- A URL starting with `https://` uses an **access token**.

Nothing rewrites one form into the other. Git never waits for input: a missing key, a key with a passphrase and no agent, or a missing token makes the sync fail with an error instead of hanging.

In the folder dialog of the window, the **Test connection** row runs `git ls-remote` with the same settings as the sync and shows `OK` or the error.

<details>
<summary><b>SSH</b></summary>

No credentials file is needed. Git uses your SSH agent, `~/.ssh/config` and the keys in `~/.ssh`, exactly like `git clone` in a terminal. Add your public key to your GitHub/GitLab account (or as a **Deploy Key** with write access on the repository).

To use a specific key for a host, set it in `~/.ssh/config`:

```
Host github.com
    IdentityFile ~/.ssh/id_ed25519_backup
```

A key protected by a passphrase must be loaded in the agent (`ssh-add`), since the app cannot type it.
</details>

<details>
<summary><b>HTTPS + access token</b></summary>

##### Generating a token on GitHub
1. Go to **Settings** → **Developer Settings** → **Personal access tokens** (or open this [direct link](https://github.com/settings/tokens)).
2. Generate a token with write access to the repository (`repo` scope for a classic token, **Contents: Read and write** for a fine-grained one).

##### Generating a token on GitLab
1. Go to **Preferences** → **Access Tokens**.
2. Grant the `write_repository` scope and copy the token.

##### Saving the token
Paste it in the **Access token** field of the folder dialog: the field appears when the URL starts with `https://`. It is saved in `credentials/git_credentials.json`, never in `config.yaml`, under the host of the URL, so a GitHub token and a GitLab token live side by side:

```json
{
  "tokens": {
    "github.com": "ghp_xxxxxxxxxxxxxxxxxxxx",
    "gitlab.com": "glpat-xxxxxxxxxxxxxxxx"
  }
}
```

Without a token for the host, git can still use a credential helper you configured (`git config credential.helper`).

An older file with a single `"token"` (and `"username"`) still works for every host. Its `auth_type` and `ssh_key_path` keys are ignored: set a specific key in `~/.ssh/config` instead.
</details>

#### Commit author

Commits use the `user.name` and `user.email` of the machine (`git config --global user.name "…"`). "Sync Files Bot" is used only for what is not configured.

---

#### 3. Configure your folders in `config.yaml`

Open `config.yaml` at the root of the project and define your synchronization rules using `cloud_provider: "Git"`. Each sync job specifies its own destination repository URL (`repository_url`) and target branch (`branch`):

```yaml
sync:
  - name: my_documents_backup
    cloud_provider: "Git"
    repository_url: "https://github.com/username/my-docs-backup.git" # or git@github.com:...
    branch: "main"     # Optional: target branch (defaults to 'main')
    sync_interval: 60  # in minutes
    compress: false    # Set to true to upload a single .zip archive instead of individual files
    local_path: "/home/username/Documents/Important"
    remote_path: "/backups/documents"  # Subfolder inside the destination Git repository
    exclude_patterns:  # works like a .gitignore file
      - "*.tmp"
      - ".DS_Store"

  - name: my_config_backup
    cloud_provider: "Git"
    repository_url: "https://github.com/username/my-dotfiles-backup.git"
    branch: "dev"
    sync_interval: 120
    compress: true
    local_path: "/home/username/.config"
    remote_path: "/"
```

#### How Git Synchronization Works Under the Hood
- On startup, the application clones a local working mirror of each configured repository into an excluded `.cache/git_repos/` directory.
- During scheduled sync operations, it compares file MD5 hashes to detect modifications without redundant I/O operations.
- New and modified files are staged (`git add`), committed (`git commit`), and pushed (`git push`) to the specified branch.
- Tokens and secrets are securely injected in memory during network communication and are never saved inside `.git/config` files on disk.
