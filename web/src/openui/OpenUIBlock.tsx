/**
 * @fileoverview Renders an OpenUI Lang block from a bot reply as charts,
 * tables and metric cards. Loaded lazily: the chart library only downloads
 * when a reply contains such a block. Its stylesheet follows the system
 * light/dark setting on its own.
 */
import '@openuidev/react-ui/layered/styles/index.css';

import {Renderer} from '@openuidev/react-lang';
import {openuiLibrary} from '@openuidev/react-ui/genui-lib';
import {Component, useState, type ReactNode} from 'react';

import {OpenUISource} from './OpenUISource';
import {REMOVED} from './spec';

/** The display-only subset bots are told about in their system prompt. */
const library = openuiLibrary.extend({components: {remove: REMOVED}});

/** Shows the source instead when a component throws while rendering. */
class Boundary extends Component<{fallback: ReactNode; children: ReactNode}, {failed: boolean}> {
  state = {failed: false};
  static getDerivedStateFromError() {
    return {failed: true};
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

/** Renders `source`; falls back to the raw code when a finished block renders nothing. */
export default function OpenUIBlock({source, streaming = false}: {source: string; streaming?: boolean}) {
  const [broken, setBroken] = useState(false);
  const fallback = <OpenUISource source={source} />;
  if (broken && !streaming) return fallback;
  return (
    <div className="openui-block not-prose my-2 w-full overflow-x-auto" data-testid="openui-block">
      <Boundary fallback={fallback}>
        <Renderer
          response={source}
          library={library}
          isStreaming={streaming}
          onParseResult={(result) => setBroken(!result?.root)}
        />
      </Boundary>
    </div>
  );
}
