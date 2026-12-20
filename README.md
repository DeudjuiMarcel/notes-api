# Questions de compréhension

## 1. Pourquoi un StatefulSet pour PostgreSQL et un Deployment pour l'API ?

Parce que PostgreSQL est une base de données et a besoin d'avoir une identité stable sur le cluster : si le pod est supprimé, c'est le même nom qui revient (`postgres-0`), avec sa liaison au même PVC. Le StatefulSet crée un PVC propre à chaque pod grâce à `volumeClaimTemplates`, démarre et arrête les pods dans l'ordre, et garantit qu'un seul pod écrit dans les fichiers de la base.

Alors que les pods de l'API sont interchangeables : ils sont sans état, tout ce qu'ils savent est dans la base. N'importe quel pod peut répondre à n'importe quelle requête, on peut donc en lancer plusieurs, les remplacer et les mettre à jour progressivement (rolling update) sans rien perdre.

## 2. À quoi sert le Service headless ? Quel nom DNS le pod de la base reçoit-il ?

Un Service headless (`clusterIP: None`) n'a pas d'IP virtuelle et ne répartit pas la charge : le DNS renvoie directement l'adresse du pod plutôt que l'adresse du Service. Il sert surtout à donner à chaque pod du StatefulSet un nom DNS stable.

C'est le **nom** qui est permanent, pas l'adresse : si le pod redémarre, son IP change, mais le DNS est mis à jour et le nom continue de pointer vers lui. Le nom est construit avec le nom du pod et celui du Service :

```
postgres-0.postgres.tp-etudiant01.svc.cluster.local
postgres-0.postgres                                   # depuis le même namespace
```

Le nom `postgres`, celui du Service, renvoie lui aussi l'IP du pod.

## 3. Qu'est-ce qui rend le Job d'initialisation idempotent ?

C'est le contenu des requêtes SQL d'initialisation de la base, écrites pour pouvoir être rejouées sans erreur ni doublon : `CREATE TABLE IF NOT EXISTS` ne recrée pas une table qui existe déjà, et les insertions de données de départ utilisent `ON CONFLICT DO NOTHING` pour ne pas insérer deux fois les mêmes lignes.

C'est indispensable parce qu'un Job peut être rejoué : à chaque déploiement, à chaque tentative après un échec (`backoffLimit`), ou lors d'une reconstruction. Lancé une fois ou dix fois, il doit laisser la base dans le même état.

## 4. Pourquoi taguer l'image avec le hash du commit plutôt qu'utiliser uniquement `latest` ?

Parce que ça nous donne une bonne cohérence et traçabilité des images en liaison avec les commits : on sait exactement quel code tourne, ce qui permet de déboguer facilement et de revenir en arrière. Concrètement :

- `latest` est une étiquette qui bouge : elle ne dit pas quel code se trouve dans l'image ;
- si on redéploie toujours `latest`, le champ `image` du Deployment ne change pas : Kubernetes ne voit aucune modification et ne lance pas de rollout. Avec `imagePullPolicy: IfNotPresent`, un nœud peut même continuer à utiliser une ancienne image en cache ;
- chaque révision du Deployment pointe vers une image différente : `oc rollout undo` revient vraiment à l'image précédente, et le `change-cause` indique le commit de chaque révision.

## 5. Pourquoi le rollback est-il dans `finally`, et pourquoi ne faut-il pas faire de rollback si le build échoue ?

Parce que, quoi qu'il se passe, on ne doit pas laisser l'application interrompue. Dans un Pipeline, les tâches normales s'arrêtent à la première erreur : une tâche de rollback placée après le déploiement ne s'exécuterait jamais, justement quand le déploiement échoue. La partie `finally`, elle, s'exécute toujours. Et ce n'est que là qu'on peut avoir le statut des autres tâches de validation du déploiement (`$(tasks.deploy.status)`, `$(tasks.smoke-test.status)`). Le rollback n'est donc lancé que si `deploy` ou `smoke-test` a échoué, pas à chaque fois.

Si le build échoue, on n'a pas fait de déploiement : le pipeline s'est arrêté, `deploy` a le statut `None`, et la version précédente tourne toujours, intacte. Un rollback serait même dangereux : `oc rollout undo` reviendrait à la révision *d'avant*, et remplacerait la version qui fonctionne par une version plus ancienne.

## 6. Pourquoi est-il indispensable que la v2 soit compatible avec le schéma de la v1 pour le blue/green et le canary ?

Parce que les deux versions de l'application utilisent la même base de données, et surtout **en même temps** : en canary, une partie des utilisateurs est sur la v2 pendant que les autres restent sur la v1 ; en blue/green, la v1 reste prête pour un retour arrière. Si la v2 modifie le schéma de façon incompatible (colonne renommée ou supprimée, nouvelle colonne obligatoire), la v1 se met à échouer, et le retour arrière vers la v1, rapide en théorie, ne fonctionne plus puisque la base a déjà changé.


## 7. Comparez le rolling update, le blue/green et le canary

Le rolling update permet de faire une mise à jour en remplaçant les pods un à un par des nouveaux. Ça nous assure une sécurité en termes de coupure et de ressources ; le retour en arrière est aussi facile avec un `undo`, car l'ancien ReplicaSet est encore là, mais il refait un remplacement progressif. En blue/green, la bascule est presque instantanée, mais elle demande plus de ressources car il faut deux déploiements complets actifs ; le retour en arrière est instantané aussi. En canary, on teste la nouvelle version de manière progressive sur une partie des utilisateurs, en surveillant les métriques, et la fin ressemble à un rolling update.

| | Rolling update | Blue/green | Canary |
| --- | --- | --- | --- |
| **Coupure** | Aucune, si les probes sont correctes | Aucune : bascule d'un coup | Aucune |
| **Ressources** | Faible surcoût : quelques pods en plus (`maxSurge`) | Le double : deux versions complètes | Faible : quelques pods de la nouvelle version |
| **Exposition au risque** | Tous les utilisateurs, progressivement ; deux versions mélangées pendant le déploiement | Tous les utilisateurs au moment de la bascule, mais la nouvelle version a pu être testée avant | La plus faible : une petite part du trafic, observée avant d'aller plus loin |
| **Retour arrière** | `rollout undo` : quelques minutes, nouveau remplacement progressif | Instantané : on rebascule le Service ou la Route | Rapide : on remet le poids du canary à 0 |

## 8. Pourquoi l'image lance-t-elle gunicorn avec un seul worker et plusieurs threads ?

Un worker gunicorn est un **processus** séparé, avec sa propre mémoire. Les compteurs de `prometheus_client` vivent dans cette mémoire : avec plusieurs workers, chacun compterait ses propres requêtes, et `/metrics` ne renverrait que les compteurs du worker qui reçoit la requête de Prometheus. Les métriques seraient fausses et sauteraient d'une collecte à l'autre. Les **threads**, eux, partagent la mémoire du même processus : un seul jeu de compteurs, cohérent.

Les threads suffisent car l'API attend surtout la base de données (entrées-sorties), et ils permettent de servir plusieurs requêtes en même temps, y compris les probes pendant qu'une requête est lente. Pour monter en charge, on n'ajoute pas de workers : on ajoute des pods, et Kubernetes répartit le trafic. Chaque pod est collecté séparément par Prometheus, ce qui garde les métriques justes.

## 9. Pourquoi alerter sur un taux d'erreurs plutôt que sur un nombre d'erreurs ? À quoi sert `for` ?

Parce qu'un nombre d'erreurs ne veut rien dire sans le trafic : 50 erreurs sur 100 000 requêtes à l'heure de pointe, c'est négligeable ; 50 erreurs sur 60 requêtes la nuit, c'est une panne. Un seuil en nombre déclencherait pour rien quand il y a beaucoup de trafic, et ne verrait rien quand il y en a peu. Le taux (erreurs 5xx divisées par toutes les requêtes) mesure ce que vivent les utilisateurs, quel que soit le volume.

`for` impose que la condition reste vraie **pendant toute la durée indiquée** avant que l'alerte se déclenche. Entre-temps, elle reste en `Pending`. Ça évite d'être alerté pour un pic de quelques secondes : une erreur isolée, un pod qui redémarre pendant un déploiement. En contrepartie, une vraie panne est signalée avec ce délai de retard.

## 10. La readinessProbe vérifie la base de données : quel est l'avantage, et quel est l'inconvénient ?

L'avantage est qu'on est sûr que les requêtes envoyées à un pod vont fonctionner : un pod ne reçoit du trafic que s'il peut réellement joindre la base. Au démarrage, il attend que la base soit prête ; si la connexion d'un pod est coupée, il est retiré du Service au lieu de renvoyer des erreurs 500.

L'inconvénient est que, si la base tombe, on écarte **tous** les pods de l'application du Service en même temps, d'où une interruption complète, alors qu'aucun pod n'a planté. Même les routes qui n'ont pas besoin de la base (`/`, `/health`) deviennent inaccessibles, et les clients reçoivent une erreur du routeur au lieu d'un message clair. C'est exactement ce qu'on a vu en arrêtant PostgreSQL : `PostgresArrete` et `NotesApiIndisponible` se déclenchent ensemble. La probe ajoute aussi une petite charge sur la base, avec une requête toutes les quelques secondes par pod. C'est pour ça que la livenessProbe, elle, ne vérifie pas la base : sinon Kubernetes redémarrerait les pods en boucle sans rien réparer.