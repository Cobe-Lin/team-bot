/**
 * @fileoverview Which OpenUI components bots may use in chat. Shared by the
 * renderer and the prompt generator so the two never drift apart.
 *
 * Chat replies are read-only reports, so anything interactive (forms,
 * buttons, modals, editable tables) or that loads remote images is removed.
 */
export const REMOVED = [
  'Form', 'FormControl', 'Label', 'Input', 'TextArea', 'Select', 'SelectItem', 'DatePicker', 'Slider',
  'CheckBoxGroup', 'CheckBoxItem', 'RadioGroup', 'RadioItem', 'SwitchGroup', 'SwitchItem', 'Chips', 'ChipItem',
  'OptionCards', 'OptionCard', 'Button', 'Buttons', 'IconButton', 'Modal', 'EditableTable', 'Callout',
  'Image', 'ImageBlock', 'ImageGallery', 'Carousel', 'VisualCardBlock', 'VisualCardItem',
  'CompositeCardBlock', 'CompositeCardItem', 'ContextCardBlock', 'ContextCardItem', 'ImageText', 'ImageTextLarge',
  'ListBlock', 'ListItem', 'Accordion', 'AccordionItem', 'Steps', 'StepsItem',
];

/** Fence languages the chat renders as OpenUI. */
export const FENCES = ['openui-lang', 'openui'];
