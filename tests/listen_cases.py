"""
Labelled French phrases heard by an open microphone: meant for the companion, or not.

Each case is ``(phrase, last exchange or "", addressed?)``. ``DEV`` is what the rules
and the prompt were tuned on; ``HELD_OUT`` was written before any tuning and never
used to adjust anything. ``BLIND`` was written by an agent that saw neither the
rules, the prompt nor the other sets: it is the one whose rates mean something.
"""
from __future__ import annotations

_METEO = ("user: Quel temps fait-il aujourd'hui à Lyon ?\n"
          "assistant: Il pleut sur Lyon, avec 12 degrés l'après-midi.")
_CARTE = ("user: Où en est la carte sur la bulle ?\n"
          "assistant: La carte sur la bulle est terminée, elle attend ta relecture.")
_MAIL = ("user: Écris un mail à Julien pour décaler la réunion.\n"
         "assistant: C'est écrit, le mail propose jeudi à dix heures.")


def _yes(last: str, *phrases: str) -> list:
    return [(p, last, True) for p in phrases]


def _no(last: str, *phrases: str) -> list:
    return [(p, last, False) for p in phrases]


DEV = (
    _yes("",
         "Tu peux me donner la météo de demain ?",
         "Quelle heure est-il ?",
         "Rappelle-moi d'appeler le garage à dix-sept heures.",
         "Résume-moi ce que j'ai sous les yeux.",
         "C'est quoi la capitale de l'Australie ?",
         "Écris un message pour dire que j'arrive en retard.",
         "Est-ce que tu peux chercher la doc de cette librairie ?",
         "Traduis ça en anglais.",
         "Où en sont les cartes du projet ?",
         "Dis-moi ce qui bloque sur le board.",
         "Combien font quinze pour cent de deux cent quarante ?",
         "Tu m'entends ?",
         "J'aimerais que tu relises ce paragraphe.",
         "Comment on fait un rebase interactif ?",
         "Lance la carte suivante.")
    + _yes(_METEO, "Et pour demain ?", "Il faudra un parapluie ?", "Et à Paris ?")
    + _yes(_CARTE, "Marque-la comme terminée.", "Elle a pris combien de temps ?")
    + _yes(_MAIL, "Non, plus court.", "Et mets Claire en copie.")
    + _no("",
          "Je vais déjeuner avec Paul à midi.",
          "Tu as vu mon téléphone, chérie ?",
          "Est-ce que tu veux du café ?",
          "Comment ça va au bureau, Julie ?",
          "Passe-moi le sel, s'il te plaît.",
          "Oui oui, j'arrive dans deux minutes.",
          "Bon, où est-ce que j'ai mis mes clés ?",
          "Il faut vraiment qu'on parle du budget avec eux.",
          "On se voit plus tard, salut.",
          "Non mais tu te rends compte de ce qu'il a dit ?",
          "Les enfants, à table !",
          "Ah, ça compile enfin.",
          "Je pense qu'on devrait partir vers huit heures.",
          "Allô, oui, je vous entends très bien.",
          "Tu viens au cinéma ce soir ?",
          "C'est pas possible, encore une erreur.",
          "Paul, tu peux fermer la fenêtre ?",
          "Attends, je te rappelle.",
          "Merci beaucoup, bonne journée à vous aussi.",
          "Le train avait quarante minutes de retard.")
    + _no(_METEO, "Bon, je prends le vélo quand même.", "Chérie, prends ton manteau.")
    + _no(_CARTE, "Super, je vais me chercher un thé.", "Marc, tu as fini ta relecture ?")
    + _no(_MAIL, "Voilà, ça c'est fait.", "Je ne te parlais pas.")
)

HELD_OUT = (
    _yes("",
         "Peux-tu me dire combien de jours il reste avant Noël ?",
         "Ajoute du lait à la liste des courses.",
         "Qu'est-ce que ça veut dire, idempotent ?",
         "Montre-moi les dernières notifications.",
         "Tu pourrais reformuler ma phrase ?",
         "Quel est le taux de TVA sur la restauration ?",
         "Retiens que la démo est vendredi.",
         "Explique-moi cette erreur à l'écran.",
         "Est-ce que la carte douze est finie ?",
         "Donne-moi trois idées de titre.",
         "Pourquoi le build a échoué ?",
         "J'ai besoin d'un mail pour le client.",
         "Cherche un restaurant italien dans le quartier.",
         "Ça fait combien en dollars, cent euros ?",
         "Arrête de me répéter les notifications du board.")
    + _yes(_METEO, "Et après-demain ?", "Dis-moi aussi pour le vent.")
    + _yes(_CARTE, "Qui l'a relue ?", "Et la suivante ?")
    + _yes(_MAIL, "Envoie plutôt vendredi.", "Relis-le-moi.")
    + _no("",
          "Je te dis que la réunion est annulée.",
          "Tu as fait les courses ou pas ?",
          "Maman, tu peux venir deux secondes ?",
          "Qu'est-ce qu'on mange ce soir ?",
          "Oh là là, il est déjà tard.",
          "Il m'a répondu qu'il ne pouvait pas.",
          "Donne-moi la télécommande.",
          "Ça marche, on fait comme ça.",
          "Vous avez bien reçu notre proposition ?",
          "Arrête de sauter sur le canapé.",
          "J'ai presque fini, encore cinq minutes.",
          "Tu te souviens du nom de ce type ?",
          "Nous allons commencer par le premier point de l'ordre du jour.",
          "Bonjour, je voudrais un croissant.",
          "C'est bizarre, ça marchait hier.",
          "Sophie, tu as une minute pour regarder ça ?",
          "Elle a dit qu'elle passerait dans l'après-midi.",
          "Hmm, voyons voir.",
          "Regarde-moi ce chat, il dort dans le carton.",
          "Franchement, je n'en sais rien.")
    + _no(_METEO, "Tu as entendu, il va pleuvoir, rentre le linge.", "Bon, au boulot.")
    + _no(_CARTE, "Julien, ta carte est terminée ?", "Parfait.")
    + _no(_MAIL, "Allez, pause déjeuner.", "Tu lui as dit pour jeudi ?")
)

# Written blind (see above): never tune anything on it.
BLIND = [
    # addressed, no prior exchange
    ("rappelle-moi d'appeler le dentiste à quatorze heures", "", True),
    ("c'est quoi la capitale de l'Australie déjà", "", True),
    ("mets-moi un minuteur de dix minutes pour les pâtes", "", True),
    ("tu peux regarder ce qu'il y a sur mon écran là", "", True),
    ("traduis-moi en anglais je reviens vers vous en début de semaine prochaine", "", True),
    ("qu'est-ce qui est en cours sur le tableau", "", True),
    ("ajoute une carte pour corriger le bug de l'export PDF", "", True),
    ("cherche sur internet les horaires de la déchetterie le samedi", "", True),
    ("combien ça fait dix-sept pour cent de deux mille quatre cents", "", True),
    ("il me faudrait un mail poli pour relancer le client sur la facture", "", True),
    ("ça s'écrit comment occurrence", "", True),
    ("euh dis-moi est-ce qu'il y a des cartes bloquées", "", True),
    ("regarde ça et dis-moi pourquoi ça plante", "", True),
    ("faut que je pense à sortir les poubelles ce soir rappelle-le-moi vers vingt heures", "", True),
    ("reformule-moi ce paragraphe en un peu moins sec", "", True),
    ("il est quelle heure à Montréal en ce moment", "", True),
    ("je voudrais savoir la différence entre un prêt à taux fixe et à taux variable", "", True),
    ("passe la carte douze en terminé", "", True),
    ("note que la réunion de jeudi est décalée à seize heures et préviens-moi un quart d'heure avant", "", True),
    ("qui c'est qui a écrit Le Horla", "", True),
    ("t'as une idée de titre pour ma présentation sur la sécurité", "", True),
    ("synonyme de néanmoins", "", True),
    ("est-ce que tu m'entends", "", True),
    ("bon alors c'est quoi l'erreur dans cette fonction", "", True),
    ("résume-moi la page que j'ai devant moi", "", True),
    ("la météo de demain à Lyon", "", True),
    ("lance l'agent sur la carte de la migration", "", True),
    ("comment on dit cahier des charges en allemand", "", True),
    ("j'ai besoin que tu me rédiges un message pour dire que je serai en retard", "", True),
    ("on en est où sur le projet du site", "", True),
    # addressed, after an exchange
    ("et en livres sterling ça donne quoi", "user: combien font cinq cents euros en dollars\nassistant: Environ cinq cent quarante dollars.", True),
    ("non plus court", "user: écris un mail pour annuler le rendez-vous\nassistant: Voici une proposition, je l'ai mise à l'écran.", True),
    ("oui vas-y", "user: passe la carte quarante-deux en terminé\nassistant: Voulez-vous que je la marque comme terminée ?", True),
    ("et il est mort quand", "user: qui a peint la Joconde\nassistant: C'est Léonard de Vinci.", True),
    ("plutôt demain matin en fait", "user: rappelle-moi d'envoyer le devis ce soir\nassistant: C'est noté pour ce soir à dix-huit heures.", True),
    ("attends répète la dernière partie", "user: comment on fait une béchamel\nassistant: Faites fondre le beurre, ajoutez la farine puis le lait petit à petit.", True),
    ("merci c'est bon", "user: quelles cartes sont en retard\nassistant: Il y en a deux, la refonte du login et l'export.", True),
    ("la deuxième", "user: propose-moi des titres\nassistant: Un, Cap sur 2027. Deux, Ensemble plus loin.", True),
    ("mouais pas terrible t'as autre chose", "user: trouve un nom pour l'atelier\nassistant: Que diriez-vous de Fabrique à idées ?", True),
    ("du coup tu me l'ajoutes au tableau", "user: c'est grave ce bug de synchro\nassistant: Il peut faire perdre des données, je conseille de le traiter vite.", True),
    # not addressed, no prior exchange
    ("tu peux me passer le chargeur s'il te plaît", "", False),
    ("Julie tu as eu le temps de regarder la maquette", "", False),
    ("oui allô oui je vous entends très bien", "", False),
    ("on mange quoi ce soir", "", False),
    ("Filou descends du canapé tout de suite", "", False),
    ("mais où est-ce que j'ai mis mes clés moi", "", False),
    ("bon alors si je clique là qu'est-ce qui se passe", "", False),
    ("ah non mais c'est pas vrai encore cette erreur", "", False),
    ("je vous envoie le devis dans la journée sans faute", "", False),
    ("les enfants on part dans cinq minutes mettez vos chaussures", "", False),
    ("article sept le locataire s'engage à entretenir les lieux", "", False),
    ("faut que je pense à rappeler maman", "", False),
    ("tu me rappelles ce soir pour me dire", "", False),
    ("attends je te mets sur haut-parleur", "", False),
    ("est-ce que tu as pensé à aller chercher le pain", "", False),
    ("alors import os import sys voilà", "", False),
    ("non mais lui il m'a dit que c'était livré la semaine dernière", "", False),
    ("c'est qui qui a encore laissé la porte ouverte", "", False),
    ("viens là mon grand oui t'es beau toi", "", False),
    ("franchement ce tableau il est illisible", "", False),
    ("écoute on en reparle lundi avec toute l'équipe", "", False),
    ("cher monsieur suite à notre entretien du douze courant", "", False),
    ("qu'est-ce que je voulais faire déjà", "", False),
    ("chéri t'as vu l'heure", "", False),
    ("vous pouvez me redonner votre numéro de dossier", "", False),
    ("hop on enregistre et on ferme", "", False),
    ("maman regarde mon dessin", "", False),
    ("si tu veux je t'envoie le lien après la réunion", "", False),
    ("trois cent quarante plus soixante ça nous fait quatre cents", "", False),
    ("arrête de miauler tu as déjà mangé", "", False),
    ("il faudrait vraiment qu'on refasse la peinture ici", "", False),
    ("ouais ouais non je suis en télétravail aujourd'hui", "", False),
    ("ferme la fenêtre il fait froid", "", False),
    ("pourquoi ça marche pas ce truc", "", False),
    # not addressed, after an exchange
    ("ah tiens t'es rentré ça a été ta journée", "user: la météo de demain\nassistant: Demain il pleuvra le matin, avec douze degrés l'après-midi.", False),
    ("ok donc je disais on décale la livraison à vendredi", "user: rappelle-moi la date de la démo\nassistant: La démo est prévue le vingt-deux.", False),
    ("n'importe quoi", "user: qui a gagné le tour de France en 1998\nassistant: C'est Marco Pantani.", False),
    ("oui allô ah bonjour docteur", "user: mets un minuteur de cinq minutes\nassistant: C'est parti pour cinq minutes.", False),
    ("Thomas viens voir ce qu'il m'a sorti", "user: écris un poème sur les réunions\nassistant: Voilà, il est affiché.", False),
    ("bon je vais me faire un café", "user: ajoute une carte pour la doc\nassistant: La carte est créée.", False),
]
