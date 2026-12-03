"""Validated topic colors as an external stylesheet compatible with the CSP."""
import re


def topic_styles(topics):
    rules = []
    for topic in topics:
        color = topic.color if re.fullmatch(r'#[0-9a-fA-F]{6}', topic.color or '') else '#3b82f6'
        rgb = [int(color[i:i+2], 16)/255 for i in (1,3,5)]
        linear = [c/12.92 if c <= .04045 else ((c+.055)/1.055)**2.4 for c in rgb]
        luminance = sum(c*w for c,w in zip(linear, (.2126,.7152,.0722)))
        text = '#000000' if (luminance+.05)/.05 >= 1.05/(luminance+.05) else '#ffffff'
        rules.append(f'.topic-label.topic-{topic.id} {{ --topic-color: {color}; background-color: {color}; color: {text}; }}')
        rules.append('@supports (background: color-mix(in srgb, white, black)) {'
                     f'.topic-label.topic-{topic.id} {{ background-color: color-mix(in srgb, {color} 15%, var(--card)); color: var(--text); }}'
                     '}')
    return '\n'.join(rules)
