# Installer Spring Shield et Enterprise IT sur Windows

Le dossier de démarrage contient `start-spring-shield.ps1`, `shield/`, `agents/` et `enterprise-it-platform/`. Le ZIP réunit les deux dépôts au bon emplacement.

## 1. Récupérer les fichiers

Décompressez le ZIP dans un dossier de travail. Si vous préférez GitHub, lancez ces commandes dans PowerShell depuis le dossier de votre choix.

```powershell
git clone --branch fix/agent-orchestrator-and-reviewer https://github.com/najctl/Spring-Shield-RASP.git Spring-Shield-RASP
Set-Location .\Spring-Shield-RASP
git clone --branch codex/enterprise-it-mvp https://github.com/spring-shield-team/enterprise-it-platform.git enterprise-it-platform
```

## 2. Préparer le PC

Installez Docker Desktop en mode conteneurs Linux, PowerShell 7, un JDK 21 avec `keytool`, Maven et Node.js 24 avec npm. Démarrez Docker Desktop. Le premier lancement télécharge les dépendances et les images Docker.

Dans `agents/investigator/`, créez un fichier exactement nommé `.env` avec une seule ligne. Remplacez le texte d’exemple par votre propre clé Groq ou par une clé reçue en privé.

```dotenv
GROQ_API_KEY=VOTRE_CLE_GROQ
```

## 3. Démarrer et ouvrir les interfaces

Ouvrez PowerShell 7 dans le dossier qui contient `start-spring-shield.ps1`.

```powershell
.\start-spring-shield.ps1 -LocalSampleData -ProtectDirectory -GroqModel openai/gpt-oss-120b
```

Commencez avec un environnement Docker neuf pour le projet. Au premier lancement sur des volumes neufs, le lanceur prépare l’import de démarrage du realm Keycloak et crée ses propres identifiants Shield. Si vous réutilisez un ancien realm, reportez-vous aux instructions de migration du README.

| Interface | Adresse | Accès |
| --- | --- | --- |
| Enterprise IT | http://localhost:8080/ | **Sign in with Keycloak**. Utilisez `leila.amrani` et le mot de passe de démonstration indiqué dans [DEMO_GUIDE.md](enterprise-it-platform/DEMO_GUIDE.md). |
| Shield | https://localhost:8098/ | Le jeton `SHIELD_ADMIN_TOKEN` se trouve dans `shield/.env`, généré au démarrage. Le certificat local se trouve dans `shield/data/tls/localhost.pem`. |

Dans Shield, ouvrez **Services** pour vérifier les inscriptions. Le [README principal](README.md) décrit le scénario de bout en bout.

## Ce qui reste privé

La clé Groq est nécessaire au premier démarrage. Sur un autre PC, le lanceur génère ses propres jetons, mots de passe de service, comptes techniques et certificat. Les données, comptes et rapports de l’installation d’origine restent dans ses volumes Docker. Le ZIP installe une instance de démonstration séparée.
